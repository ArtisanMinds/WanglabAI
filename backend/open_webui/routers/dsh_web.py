"""Authenticated same-origin proxy for the native DSH Web application.

The browser talks only to ``/api/v1/wanglab/dsh/chats/{chat_id}``. This router
routes Harness traffic to the shared DSH pool and workspace or PTY traffic to
the user's executor without exposing either service credential to the browser.
"""

from __future__ import annotations

import asyncio
import math
import base64
import binascii
import hashlib
import json
import logging
import mimetypes
import os
import re
import threading
import time
import uuid
import weakref
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import AsyncIterator, Coroutine, Literal, Optional
from urllib.parse import quote, urlencode, urlsplit

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import Response, StreamingResponse, JSONResponse
from pydantic import BaseModel, Field, StrictBool
from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError
from starlette.websockets import WebSocketDisconnected, WebSocketState
from open_webui.env import (
    AGENT_DEFAULT_TERMINAL_ID,
    AGENT_HARNESS_PUBLIC_GATEWAY_URL,
    AGENT_MAX_CONCURRENT_JOBS_PER_USER,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_WORKSPACE_QUOTA_BYTES,
    BYPASS_MODEL_ACCESS_CONTROL,
    ENABLE_AGENT_RUNTIME,
    ENABLE_LIBRARY,
    REDIS_KEY_PREFIX,
)
from open_webui.models.agents import (
    ACTIVE_RUN_STATUSES,
    TERMINAL_RUN_STATUSES,
    AgentRunConflict,
    Agents,
)
from open_webui.models.chats import ChatForm, Chats
from open_webui.models.folders import (
    FolderForm,
    FolderWorkspace,
    Folders,
    folder_workspace_bindings,
)
from open_webui.models.models import Models
from open_webui.models.projects import ProjectForm, ProjectsTable
from open_webui.models.storage import StorageLedger
from open_webui.models.users import Users
from open_webui.routers.agent_files import (
    WorkspaceScope, upload_to_workspace, _storage, _stored_file_sources, _workspace_upload_lifecycle, list_workspace_directory,
    shared_folder_workspace_scope, PRIVATE_WORKSPACE_DIRECTORIES,
)
from open_webui.utils.dsh_workspace_cache import WorkspaceListingCache
from open_webui.utils.dsh_static_archive import archived_static_response
from open_webui.routers.dsh_attachments import router as attachment_router
from open_webui.routers.dsh_browser import router as dsh_browser_router
from open_webui.routers.dsh_office import router as dsh_office_router
from open_webui.routers.dsh_history import router as history_router
from open_webui.socket.main import get_event_emitter
from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES, MAX_COMPOSER_FILES
from open_webui.utils.agent_events import wait_for_agent_event
from open_webui.utils.agent_runtime import (
    UnsupportedModelProtocol,
    cancel_agent_run,
    enqueue_agent_run,
    finish_agent_run,
    is_image_model,
    managed_dsh_provider_name,
    prepare_agent_run,
    protocol_for_model,
)
from open_webui.utils.agent_terminal import (
    _WorkspaceExecutorIdle,
    existing_agent_runtime_route,
    ensure_agent_runtime,
    get_agent_terminal_connection,
    mint_executor_route_token,
    invalidate_agent_runtime_route,
    gpu_terminal_route,
    touch_agent_runtime_activity,
)
from open_webui.utils.agent_workspace import (
    conversation_execution_root,
    AGENT_WORKSPACE_ROOT,
    AGENT_CONVERSATION_WORKSPACE_DIRECTORY,
    AGENT_GENERAL_WORKSPACE_DIRECTORY,
    AGENT_WORKSPACE_PROJECTS_DIRECTORY,
    agent_terminal_base_url,
    conversation_workspace_path,
    project_workspace_path,
    translate_moved_path,
    workspace_headers,
    workspace_key,
    workspace_move_entries,
)
from open_webui.utils.auth import get_verified_user, get_verified_user_by_token
from open_webui.utils.chat_ownership import has_explicit_dsh_binding
from open_webui.utils.credit.utils import ensure_sufficient_credit
from open_webui.utils.dsh_presets import (
    DSH_PUBLIC_AGENT_PRESETS,
    DSH_WIRE_AGENT_PRESETS,
    normalize_dsh_agent_preset,
)
from open_webui.utils.dsh_session_lifecycle import DshSessionIdentityError, dsh_session_preset, ensure_dsh_session
from open_webui.utils.dsh_image_admission import (
    CONVERTIBLE_IMAGE_MEDIA_TYPES,
    NativeImageNormalizationError,
    native_prompt_images_need_conversion,
    normalize_native_prompt_images,
)
from open_webui.utils.harness_pool import (
    HarnessPoolConfigurationError,
    assigned_harness_worker,
    harness_worker_headers,
    select_harness_worker,
)
from open_webui.utils.harness_runtime import (
    HarnessRpcError,
    _catalog_model_id,
    _catalog_provider_for_model,
    _declared_input_modalities,
    _dsh_profile_overrides,
    _has_explicit_context_window,
    _model_context_window,
)
from open_webui.utils.local_agent_dispatch import enqueue_local_agent_run
from open_webui.utils.models import (
    check_model_access,
    get_filtered_models,
)
from open_webui.utils.model_prices import published_price
from open_webui.utils.model_capabilities import (
    is_web_tool_model, session_web_tool_defaults,
)
from open_webui.utils.model_presentation import (
    model_display_tags,
    model_group_icon_url,
    model_group_name,
    sort_model_directory,
    with_default_model_group,
)
from open_webui.utils.provider_models import (
    build_connection_model_entries,
    has_configured_connection_models,
)
from starlette.background import BackgroundTask
from starlette.requests import ClientDisconnect

log = logging.getLogger(__name__)

BYPASS_ADMIN_ACCESS_CONTROL = (
    os.environ.get("BYPASS_ADMIN_ACCESS_CONTROL", "False").lower() == "true"
)

from open_webui.utils.dsh_wire import remote_request
from open_webui.utils.dsh_scope_wire import internal_request, session_address_allowed, subagent_public_record, workspace_path_allowed, scoped_access_baseline, ScopedStreams
from open_webui.utils.dsh_wire_compat import (
    DSH_WIRE_HEADER, DSH_WIRE_QUERY, DSH_WIRE_VERSION, LEGACY_DSH_WIRE,
    browser_wire_version, adapt_browser_stream_open, adapt_browser_stream_item,
    legacy_projection_baseline,
)
from open_webui.utils.dsh_workspace_wire import bounded_integer, file_metadata, text_page, binary_response, MAX_PAGE_BYTES, MAX_LINES

# The scope lasts only as long as its authenticated browser carrier.
_dsh_event_results: dict[tuple[str, str, str, str], ScopedStreams] = {}

router = APIRouter()
router.include_router(attachment_router)
router.include_router(history_router)
router.include_router(dsh_browser_router)
router.include_router(dsh_office_router)

DSH_WEB_BASE_PATH = "/api/v1/wanglab/dsh"
# Static DSH files are immutable build output.  Keep them below the same
# authenticated namespace as the chat proxy, but outside ``/chats/{id}`` so a
# browser can reuse one copy while switching conversations.
DSH_STATIC_BASE_PATH = DSH_WEB_BASE_PATH
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_REQUEST_HEADERS = frozenset(
    {
        "accept",
        "accept-language",
        "cache-control",
        "content-type",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-unmodified-since",
        "range",
        "user-agent",
    }
)
_PRIVATE_PATH_PREFIXES = ("api", "plugins/events")
_STATIC_DOCUMENT_PATHS = frozenset(
    {
        "manifest.webmanifest",
        "favicon.svg",
        "favicon.ico",
        "apple-touch-icon.png",
    }
)
# These are the DSH methods whose payload contains a session identity.  Keep
# the list in sync with DSH's host/apiproxy RpcMethodMap: WangH validates the
# boundary, but DSH remains the owner of the method semantics and responses.
_SESSION_SCOPED_RPC_METHODS = frozenset(
    {
        "session.list",
        "session.search",
        "session.create",
        "session.history",
        "session.projections",
        "session.models",
        "session.selectModel",
        "session.editAssistantText",
        "session.setTools",
        "session.setPermission",
        "session.rename",
        "session.refreshTitle",
        "session.generateTags",
        "session.fork",
        "session.prompt",
        "session.attachment",
        "session.updateQueue",
        "session.cancel",
        "subagent.list",
        "subagent.history",
        "subagent.prompt",
        "subagent.interrupt",
        "host.listDirectory",
        "host.createDirectory",
        "host.readFile",
        "host.openPath",
        "host.pickDirectory",
        "workspace.insertSessionBefore",
        "workspace.archiveSession",
        "workspace.list",
        "workspace.create",
        "workspace.rename",
        "workspace.delete",
        "workspace.insertBefore",
        "skill.list",
        "skill.select",
        "tool.list",
        "tool.select",
        "agentPreset.select",
        "agentTeams.setEnabled",
        "goal.create",
        "goal.edit",
        "goal.pause",
        "goal.resume",
        "goal.complete",
        "goal.clear",
    }
)
_SESSION_ID_REQUIRED_RPC_METHODS = frozenset(
    {
        "session.projections",
        "session.models",
        "session.selectModel",
        "session.editAssistantText",
        "session.setTools",
        "session.setPermission",
        "session.rename",
        "session.refreshTitle",
        "session.generateTags",
        "session.fork",
        "session.prompt",
        "session.attachment",
        "session.updateQueue",
        "session.cancel",
        "workspace.insertSessionBefore",
        "workspace.archiveSession",
        "skill.list",
        "skill.select",
        "tool.list",
        "tool.select",
        "agentPreset.select",
        "agentTeams.setEnabled",
        "goal.create",
        "goal.edit",
        "goal.pause",
        "goal.resume",
        "goal.complete",
        "goal.clear",
        "host.readFile",
    }
)
_SUBAGENT_RPC_METHODS = frozenset(
    {"subagent.list", "subagent.history", "subagent.prompt", "subagent.interrupt"}
)
_OPTIONAL_SESSION_ID_RPC_METHODS = frozenset(
    {"host.listDirectory", "host.createDirectory"}
)
_DISABLED_AGENT_PRESET_METHODS = frozenset({"agentPreset.openDocument"})
_AGENT_MODE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_AGENT_MODE_LIMIT = 32
_DSH_SCOPE_SESSION_LIMIT = 512
# DSH owns the durable lineage.  This small process-local index only remembers
# child ids observed on the wire so a browser can continue a fork immediately;
# a reconnect repopulates it from session.list/subagent.list.  It is never a
# transcript or usage cache and is safe to discard on process restart.
_dsh_scope_sessions: dict[tuple[str, str], set[str]] = {}
_dsh_scope_subagents: dict[tuple[str, str, str], dict[str, tuple[str, str]]] = {}
# Workspace ids are opaque DSH registry identifiers.  Keep only ids observed
# in this chat's filtered workspace baseline so mutation RPCs cannot target a
# different project even when a client fabricates a valid-looking id.
_dsh_scope_workspaces: dict[tuple[str, str], set[str]] = {}
_proxy_sessions: dict[tuple[int, bool], aiohttp.ClientSession] = {}
_proxy_session_locks: dict[tuple[int, bool], asyncio.Lock] = {}
_catalog_sync_locks: dict[tuple[int, str, str, str], asyncio.Lock] = {}
_catalog_sync_completed: dict[tuple[int, str, str, str], tuple[str, float]] = {}
_catalog_sync_tasks: dict[tuple[int, str, str, str, str], asyncio.Task] = {}
# The OpenWebUI model directory is normally held in ``app.state.MODELS``.  A
# cold process may not have populated that RedisDict yet (and provider
# discovery can be unavailable), so keep a very short process-local cache of
# the normalized administrator directory and fall back to the durable Model
# rows below.  The cache is explicitly invalidated by model/config writes and
# the TTL bounds staleness when another worker changes the catalog.
_managed_model_catalog_cache: tuple[object, str, float, dict[str, dict]] | None = None
_managed_model_catalog_lock = threading.Lock()
_MANAGED_MODEL_CATALOG_CACHE_SECONDS = 1.0
# Workers share a Redis generation that every invalidation advances after its
# commit, so a cached catalog can live longer without outliving a model or
# access-grant change in another process. Without Redis, keep the 1 s bound.
_MANAGED_MODEL_CATALOG_SHARED_CACHE_SECONDS = 15.0
_MANAGED_MODEL_CATALOG_GENERATION_KEY = f"{REDIS_KEY_PREFIX}:wangh:model-catalog:generation"
_managed_model_catalog_generation: str | None = None
# Per-user authorized catalogs, reused across requests (opening a chat issues
# several model reads). Keyed by the same generation, so any model, grant or
# group-membership change in any worker discards them.
_authorized_model_catalog_cache: dict[tuple[str, bool], tuple[int, float, dict[str, dict]]] = {}
_terminal_locks: weakref.WeakValueDictionary[tuple[int, str, str], asyncio.Lock] = (
    weakref.WeakValueDictionary()
)
_terminal_leases: dict[tuple[int, str, str], str] = {}
_terminal_expiry_tasks: dict[tuple[int, str, str], asyncio.Task] = {}
_terminal_attached: set[tuple[tuple[int, str, str], str]] = set()
_draft_materialization_locks: weakref.WeakValueDictionary[
    tuple[str, str], asyncio.Lock
] = weakref.WeakValueDictionary()
_draft_contexts: dict[tuple[str, str], dict[str, object]] = {}
_workspace_rebind_locks: weakref.WeakValueDictionary[
    tuple[int, str, str], asyncio.Lock
] = weakref.WeakValueDictionary()
_prompt_image_locks: weakref.WeakValueDictionary[
    tuple[int, str, str], asyncio.Lock
] = weakref.WeakValueDictionary()
_workspace_archive_tasks: set[asyncio.Task] = set()
_draft_cleanup_at = 0.0
_TERMINAL_ATTACH_TIMEOUT_SECONDS = 20.0
_TERMINAL_ATTACHED_LEASE_SECONDS = 30
_TERMINAL_LEASE_CHECK_SECONDS = 2.0
_TERMINAL_TAB_LIMIT = max(1, min(4, AGENT_MAX_CONCURRENT_JOBS_PER_USER))
# A cold PTY path has seven sequential 15-second-bounded upstream operations,
# including cleanup after a malformed create response. Keep the ownership lock
# beyond that complete window so another WebUI worker cannot mutate the same PTY.
_TERMINAL_LOCK_SECONDS = 120
_TERMINAL_LOCK_WAIT_SECONDS = 8.0
_TERMINAL_REDIS_PREFIX = f"{REDIS_KEY_PREFIX}:wangh:terminal"
_WORKSPACE_DIRECTORY_MAX_ENTRIES = 1000
_WORKSPACE_FILE_MAX_BYTES = 50 * 1024 * 1024
_FILE_REFERENCE_MAX_RESULTS = 20
_DRAFT_CLEANUP_INTERVAL_SECONDS = 60.0
_DSH_WEBSOCKET_HANDSHAKE_TIMEOUT_SECONDS = 12.0
_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS = 25.0
try:
    _DRAFT_TTL_SECONDS = max(
        300,
        int(os.environ.get("WANGLAB_DSH_DRAFT_TTL_SECONDS", "3600")),
    )
except (TypeError, ValueError):
    _DRAFT_TTL_SECONDS = 3600
Projects = ProjectsTable()

_DSH_DRAFT_ID = re.compile(r"^draft-[0-9a-f]{32}$")

_TERMINAL_COMPARE_DELETE_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if not current then
  return 0
end
for index = 1, #ARGV do
  if current == ARGV[index] then
    redis.call('DEL', KEYS[1])
    return 1
  end
end
return 0
"""
_TERMINAL_ATTACH_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
return 1
"""
_TERMINAL_REFRESH_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""


def invalidate_managed_model_catalog_cache() -> None:
    """Reload model policy; only changed route signatures need DSH reconciliation."""

    global _managed_model_catalog_cache, _managed_model_catalog_generation
    with _managed_model_catalog_lock:
        _managed_model_catalog_cache = None
        _managed_model_catalog_generation = None
        _authorized_model_catalog_cache.clear()
    client = _model_catalog_redis()
    if client is None:
        return
    try:
        client.incr(_MANAGED_MODEL_CATALOG_GENERATION_KEY)
    except Exception:
        log.warning("Could not publish model catalog invalidation", exc_info=True)


def _model_catalog_redis():
    from open_webui.utils.redis import get_redis_client

    return get_redis_client()


def _shared_model_catalog_generation() -> str | None:
    """Return the cross-worker catalog generation, or None when unavailable."""

    client = _model_catalog_redis()
    if client is None:
        return None
    try:
        return str(client.get(_MANAGED_MODEL_CATALOG_GENERATION_KEY) or "0")
    except Exception:
        log.warning("Could not read model catalog generation", exc_info=True)
        return None


def _is_dsh_draft_id(value: object) -> bool:
    """Return whether a route id is a browser-minted, non-durable draft."""

    return isinstance(value, str) and _DSH_DRAFT_ID.fullmatch(value) is not None


def _cleanup_expired_dsh_drafts() -> None:
    """Reap only process-local draft metadata.

    Draft cleanup must never delete durable OpenWebUI chats or DSH sessions.
    Those rows may contain user history and are owned by the development
    database just like any other conversation.  Durable cleanup, if ever
    needed, is an explicit operator action outside request handling.
    """
    global _draft_cleanup_at
    now = time.monotonic()
    if now - _draft_cleanup_at < _DRAFT_CLEANUP_INTERVAL_SECONDS:
        return
    _draft_cleanup_at = now
    cutoff = time.time() - _DRAFT_TTL_SECONDS
    for key, value in list(_draft_contexts.items()):
        if float(value.get("updated_at") or 0) < cutoff:
            _draft_contexts.pop(key, None)


@dataclass(frozen=True)
class DshProxyTarget:
    """One server-only route to a user's DSH Web host."""

    base_url: str
    headers: dict[str, str]
    connection: dict
    policy_id: str
    context_id: str
    direct: bool


@dataclass(frozen=True)
class DshChatContext:
    """Owned WangH chat and the durable DSH session bound to it."""

    chat_id: str
    chat: object
    session: object
    executor_root: str | None = None

    @property
    def harness_session_id(self) -> str:
        return str(_session_value(self.session, "harness_session_id") or "")

    @property
    def terminal_context_id(self) -> str:
        # A user owns one provisioned Agent/Terminal. Project and chat
        # isolation is expressed by cwd, not by spawning runtime contexts.
        return "default"

    @property
    def storage_namespace(self) -> str:
        return f"wangh:{_session_value(self.session, 'user_id')}:{self.chat_id}"

    @property
    def workspace_root(self) -> str:
        if self.executor_root is not None:
            return self.executor_root
        project_id = _session_value(self.session, "project_id")
        state = _session_value(self.session, "context_state", {}) or {}
        return conversation_workspace_path(
            project_id,
            str(_session_value(self.session, "user_id") or ""),
            self.chat_id,
            workspace_root=state.get("workspace_root"),
        )


def _folder_path(folder, by_id: dict) -> list[str]:
    """Owned ancestor names down to ``folder``, as the host folder catalog labels it."""
    path, seen = [], set()
    while folder is not None and folder.id not in seen:
        seen.add(folder.id)
        path.insert(0, str(_chat_value(folder, "name") or ""))
        folder = by_id.get(_chat_value(folder, "parent_id"))
    return path


def _workspace_folder_catalog(folders, directories) -> list[dict[str, object]]:
    """Project an already loaded folder catalog without reading chat or run state."""
    by_id = {str(folder.id): folder for folder in folders}
    paths = {folder.id: _folder_path(folder, by_id) for folder in folders}
    return [
        {"id": str(folder.id), "name": str(folder.name or ""),
         "parentId": folder.parent_id if folder.parent_id in by_id else None,
         "projectId": directories[folder.id].project_id,
         "root": directories[folder.id].root, "label": " / ".join(paths[folder.id])}
        for folder in sorted(folders, key=lambda item: [name.casefold() for name in paths[item.id]])
    ]


def _workspace_binding_payload(user, context: DshChatContext) -> dict[str, object]:
    """Return the current execution root and the user's native Folders."""
    current_id = _session_value(context.session, "project_id")
    folders = Folders.get_folders_by_user_id(str(user.id)) or []
    by_id = {str(_chat_value(folder, "id")): folder for folder in folders}
    # Every owned folder, empty or nested, is a picker choice; the full path
    # keeps same-named subfolders apart, matching the host catalog.
    directories = folder_workspace_bindings(folders)
    chat_folder_id = _workspace_folder_id(context, folders)
    if chat_folder_id not in by_id:
        chat_folder_id = None
    root = context.workspace_root
    selected = directories.get(chat_folder_id)
    if selected is None:
        selected = next(
            (item for item in directories.values() if item.root == root), None
        )
    label = selected.label if selected is not None else ""
    locked = Agents.has_run_for_chat(str(user.id), context.chat_id)
    chat_id = str(context.chat_id)
    # A DSH session can be persisted before its first prompt without creating
    # an OpenWebUI chat row.  It is still the New Chat draft until the session
    # is bound to a chat; a materialized chat may keep the same draft-* route.
    # The route id is generated before OpenWebUI materializes a Chat row.  The
    # row is the navigation authority; a persisted AgentSession alone must not
    # turn a blank Workspace selection into `/c/<id>`.
    browser_draft = (
        _is_dsh_draft_id(chat_id)
        and _session_value(context.session, "chat_id") in (None, "")
        and Chats.get_chat_owner_id(chat_id) is None
    )
    return {
        "projectId": int(current_id) if current_id is not None else None,
        "root": context.workspace_root,
        **({"label": label} if label else {}),
        "locked": locked,
        "chatId": chat_id,
        "sessionId": context.harness_session_id,
        "folderId": chat_folder_id,
        "chatPath": "/" if browser_draft else f"/c/{quote(chat_id, safe='')}",
        "folders": _workspace_folder_catalog(folders, directories),
    }


async def _prepare_execution_workspace(
    request: Request, user, context: DshChatContext, *, scope: WorkspaceScope | None = None,
) -> str:
    """Ensure the selected shared root without copying conversation files."""
    from open_webui.routers.agent_files import ensure_shared_folder_workspace
    from open_webui.utils.agent_workspace import normalize_workspace_root

    binding = await _current_draft_workspace_context(user, context)
    state = _session_value(binding.session, "context_state", {}) or {}
    folder_id = scope.folder_id if scope is not None else _stored_workspace_folder_id(binding)
    if folder_id is None:
        if state.get("workspace_folder_selected") is True:
            from open_webui.routers.agent_files import _ensure_workspace_root

            root = conversation_execution_root(None, str(user.id), context.chat_id, state)
            if root != context.workspace_root:
                await _ensure_workspace_root(request, user, WorkspaceScope(str(user.id), None, None, root))
                return root
        return context.workspace_root
    scope = scope or await _current_folder_file_scope(user, binding)
    if scope is None:
        return context.workspace_root
    if (state.get("workspace_folder_id") == folder_id
            and state.get("workspace_imported_root") == scope.root):
        # Keep existing physical imports readable; new folder bindings no
        # longer create these copies.
        return normalize_workspace_root(state["workspace_imported_root"])
    prepared = await ensure_shared_folder_workspace(request, user, scope)
    if prepared.get("supported") is False:
        raise HTTPException(status_code=503, detail="Folder files are temporarily unavailable. Please try again.")
    from open_webui.utils.conversation_file_move import schedule_folder_file_migration

    # Chats filed before 0.9 left their files in private dirs.
    schedule_folder_file_migration(request, user, scope.folder_id)
    return scope.root


async def _terminal_execution_context(user, context: DshChatContext) -> DshChatContext:
    """Bind only the shell surface, never the native DSH session, to its folder."""
    context = await _current_draft_workspace_context(user, context)
    folder_id = _stored_workspace_folder_id(context)
    if folder_id is None:
        state = _session_value(context.session, "context_state", {}) or {}
        if state.get("workspace_folder_selected") is True:
            return replace(context, executor_root=conversation_execution_root(None, str(user.id), context.chat_id, state))
        return context
    from open_webui.utils.agent_workspace import normalize_workspace_root

    state = _session_value(context.session, "context_state", {}) or {}
    scope = await _current_folder_file_scope(user, context)
    if (scope is not None and state.get("workspace_imported_root") == scope.root
            and state.get("workspace_folder_id") == folder_id):
        return replace(context, executor_root=normalize_workspace_root(state["workspace_imported_root"]))
    return replace(context, executor_root=scope.root) if scope is not None else context


def _workspace_harness_session_id(
    user_id: str,
    chat_id: str,
    project_id: int | None,
    previous_session_id: str = "",
    workspace_root: str = "",
) -> str:
    """Derive a retry-stable identity that never reuses an archived binding."""

    scope = str(project_id) if project_id is not None else "conversation"
    root = workspace_root or conversation_workspace_path(project_id, user_id, chat_id)
    return str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"wangh:workspace:{user_id}:{chat_id}:{scope}:{previous_session_id}:{root}",
        )
    )


async def _archive_replaced_workspace_session(
    request: Request,
    user,
    *,
    chat_id: str,
    previous_session_id: str,
    context_id: str,
    affinity_key: str,
    agent_session: object,
) -> None:
    """Archive the superseded native session after a binding commit.

    Workspace selection is a metadata operation.  The embedded runtime owns
    the one ``session.create`` needed for the new cwd, so the request path must
    not wait for a second DSH round trip.  Cleanup is best effort and is
    skipped when another switch has already made this id current.
    """

    if not previous_session_id:
        return
    try:
        current = _resolve_chat_context(user, chat_id)
        if current.harness_session_id == previous_session_id:
            return
    except Exception:
        # A route that disappeared still has no user-visible session to keep;
        # attempt the native archive and let DSH report an absent id.
        pass
    try:
        target = await _resolve_target(
            request,
            user,
            context_id=context_id,
            affinity_key=affinity_key,
            agent_session=agent_session,
        )
        await _target_rpc(
            target,
            "workspace.archiveSession",
            {"sessionId": previous_session_id},
            rpc_id=f"wangh-workspace-archive:{chat_id}:{uuid.uuid4().hex}",
        )
    except RuntimeError as error:
        if "session-not-found" not in str(error):
            log.warning(
                "Could not archive replaced DSH workspace session %s",
                previous_session_id,
                exc_info=True,
            )
    except Exception:
        log.warning(
            "Could not archive replaced DSH workspace session %s",
            previous_session_id,
            exc_info=True,
        )


def _new_proxy_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(
            limit=128,
            limit_per_host=64,
            # Worker replacement can assign its old IP to another container.
            # Resolve each new connection through Docker's current service DNS.
            use_dns_cache=False,
            # Expire idle connections before Node's five-second keep-alive timeout.
            keepalive_timeout=4,
            enable_cleanup_closed=True,
        ),
        timeout=aiohttp.ClientTimeout(
            total=None,
            connect=12,
            sock_connect=12,
            sock_read=None,
        ),
        cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False,
        skip_auto_headers={"Accept-Encoding"},
        trust_env=True,
    )


async def _get_proxy_session(*, browser: bool = False) -> aiohttp.ClientSession:
    key = (id(asyncio.get_running_loop()), browser)
    session = _proxy_sessions.get(key)
    if session is not None and not session.closed:
        return session

    lock = _proxy_session_locks.setdefault(key, asyncio.Lock())
    async with lock:
        session = _proxy_sessions.get(key)
        if session is None or session.closed:
            session = _new_proxy_session()
            _proxy_sessions[key] = session
        return session


async def close_dsh_web_proxy_sessions() -> None:
    """Close pooled proxy transports during application shutdown and tests."""

    global _draft_cleanup_at
    sessions = list(_proxy_sessions.values())
    _proxy_sessions.clear()
    _proxy_session_locks.clear()
    _catalog_sync_locks.clear()
    _catalog_sync_completed.clear()
    tasks = [*_terminal_expiry_tasks.values(), *_workspace_archive_tasks, *_catalog_sync_tasks.values()]
    _catalog_sync_tasks.clear()
    _terminal_expiry_tasks.clear()
    _terminal_locks.clear()
    _terminal_leases.clear()
    _terminal_attached.clear()
    _draft_materialization_locks.clear()
    _draft_contexts.clear()
    _workspace_rebind_locks.clear()
    _prompt_image_locks.clear()
    _workspace_archive_tasks.clear()
    _draft_cleanup_at = 0.0
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    for session in sessions:
        if not session.closed:
            await session.close()


def _policy_id(connection: dict) -> str:
    config = connection.get("config") or {}
    configured = (
        str(config.get("agent_policy_id") or "").strip()
        if isinstance(config, dict)
        else ""
    )
    return configured or str(AGENT_TERMINAL_POLICY_ID or "default")


def _scoped_base_path(chat_id: str) -> str:
    """Return the browser-visible DSH prefix for one owned chat."""

    # ``chat_id`` is a path segment, not a path.  Quote it here even though
    # FastAPI has already decoded it so a crafted id can never create another
    # proxy segment when this value is injected into HTML.
    return f"{DSH_WEB_BASE_PATH}/chats/{quote(str(chat_id), safe='')}"


def _model_icon_url(model: dict) -> str:
    """Use the administrator's authenticated display-group icon."""
    return model_group_icon_url(model_group_name(model))


def _default_image_options(user=None, model: Optional[dict] = None) -> dict:
    from open_webui.utils.image_generation import IMAGE_RESOLUTIONS, normalize_image_options

    wangh = _user_settings_dict(user).get("wangh")
    resolution = wangh.get("image_resolution") if isinstance(wangh, dict) else None
    return normalize_image_options(
        {"resolution": resolution if resolution in IMAGE_RESOLUTIONS else "1K", "aspectRatio": "auto"},
        model=model,
    )


def _session_image_options(context: Optional[DshChatContext], model_id: str, user=None, model: Optional[dict] = None) -> dict:
    from open_webui.utils.image_generation import normalize_image_options

    stored = None
    if context is not None and _session_value(context.session, "model_id") == model_id:
        stored = (_session_value(context.session, "context_state", {}) or {}).get("image_options")
    return normalize_image_options(stored or _default_image_options(user), model=model)


def _model_output_modalities(model: dict) -> list[str]:
    """Read the same text/image output flags as the administrator's model editor."""
    capabilities = _model_value(model, "capabilities")
    capabilities = capabilities if isinstance(capabilities, dict) else {}
    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") or model.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    configured = meta.get("capabilities")
    if isinstance(configured, dict):
        capabilities = {**capabilities, **configured}
    image_output = is_image_model(model)
    return [
        modality
        for modality, enabled in (
            ("text", capabilities.get("output_text", not image_output)),
            ("image", image_output),
        )
        if enabled is True
    ]


def _embedded_model_directory_scope(
    request: Request,
    user,
    *,
    authorized: dict[str, dict] | None = None,
) -> dict[str, object]:
    """Reuse the authorized directory revision without building display metadata."""

    if authorized is None:
        authorized = _authorized_model_catalog(request, user, include_images=True)
    cache_rows = []
    for model_id, model in sorted(authorized.items()):
        configured = (
            model.get("_configured_model_entry") if isinstance(model, dict) else None
        )
        configured = configured if isinstance(configured, dict) else {}
        cache_rows.append(
            {
                "id": model_id,
                "name": str(model.get("name") or ""),
                "tags": _model_tags(model),
                "isImageModel": is_image_model(model),
                "webToolDefaults": session_web_tool_defaults(),
                "inputModalities": _declared_input_modalities(model),
                "outputModalities": _model_output_modalities(model),
                "price": published_price(_dsh_catalog_model_id(model_id, model)),
                "description": str(_model_value(model, "description") or ""),
                "apiType": str(_model_value(model, "api_type") or ""),
                "catalogProvider": str(
                    _model_value(model, "catalogProvider")
                    or _model_value(model, "catalog_provider")
                    or ""
                ),
                "catalogModel": str(_model_value(model, "catalogModelId") or ""),
                "configuredModel": str(
                    configured.get("model")
                    or configured.get("id")
                    or configured.get("instant_model")
                    or configured.get("think_model")
                    or ""
                ),
            }
        )
    user_id = str(getattr(user, "id", ""))
    cache_key = hashlib.sha256(
        f"wangh-model-directory:{user_id}".encode("utf-8")
    ).hexdigest()[:24]
    app_config = request.app.state.config
    cache_revision = hashlib.sha256(
        json.dumps(
            {
                "models": cache_rows,
                "groups": getattr(app_config, "MODEL_GROUPS", None) or [],
                "order": getattr(app_config, "MODEL_ORDER_LIST", None) or [],
            },
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()[:24]
    return {"cache_key": cache_key, "cache_revision": cache_revision}


def _embedded_model_metadata(
    request: Request,
    user,
    context: DshChatContext,
) -> dict[str, object]:
    """Build the permission-filtered model snapshot needed before DSH boots."""

    authorized = _authorized_model_catalog(request, user, include_images=True)
    directory_scope = _embedded_model_directory_scope(
        request, user, authorized=authorized
    )
    icon_urls: dict[str, str] = {}
    icon_by_id: dict[str, str] = {}
    for model_id, model in authorized.items():
        icon_url = _model_icon_url(model)
        # DSH provenance may carry the managed route, the native catalog
        # provider, or the opaque catalog model id depending on whether the
        # response came from a fresh turn or a resumed/replayed turn. Keep one
        # authenticated OpenWebUI avatar for every exact identity instead of
        # falling back to a provider letter (the visible G/W collision).
        providers = {
            managed_dsh_provider_name(model_id),
            _public_dsh_group_name(model_id, model),
            str(_model_value(model, "catalogProvider") or "").strip(),
            str(_model_value(model, "catalog_provider") or "").strip(),
            str(_model_value(model, "provider_family") or "").strip(),
        }
        providers.discard("")
        model_aliases = {
            model_id,
            str(_model_value(model, "id") or "").strip(),
            str(_model_value(model, "catalogModelId") or "").strip(),
        }
        configured = (
            model.get("_configured_model_entry") if isinstance(model, dict) else None
        )
        if isinstance(configured, dict):
            for key in (
                "id",
                "model",
                "display_name",
                "name",
                "instant_model",
                "think_model",
            ):
                value = str(configured.get(key) or "").strip()
                if value:
                    model_aliases.add(value)
        providers.discard("")
        model_aliases.discard("")
        for provider in providers:
            for model_alias in model_aliases:
                identity_key = json.dumps(
                    [provider, model_alias], ensure_ascii=True, separators=(",", ":")
                )
                icon_urls[identity_key] = icon_url
        # Only unique aliases are safe for a model-id-only provenance lookup.
        # If two administrator rows share an id, BrandWordmark deliberately
        # refuses to borrow the current model's icon.
        for model_alias in model_aliases:
            previous = icon_by_id.get(model_alias)
            if previous is not None and previous != icon_url:
                icon_by_id.pop(model_alias, None)
            elif model_alias not in icon_by_id:
                icon_by_id[model_alias] = icon_url

    conversation_heading = None
    if getattr(request.app.state, "enable_library", False):
        from open_webui.utils.library.service import conversation_heading as library_heading

        conversation_heading = library_heading(str(user.id), context.chat_id)
    current_id = str(
        _session_value(context.session, "model_id") or ""
    ).strip() or _chat_model_id(context.chat)
    current = authorized.get(current_id)
    if current is None:
        return {
            "identity": None,
            "description": None,
            **({"conversation_heading": conversation_heading} if conversation_heading else {}),
            "icon_url": None,
            "icon_urls": icon_urls,
            "icon_by_id": icon_by_id,
            **directory_scope,
        }

    name = str(current.get("name") or current_id).strip() or current_id
    group_label = model_group_name(current)
    return {
        "identity": {
            "provider": managed_dsh_provider_name(current_id),
            "model": current_id,
            "name": name,
            "groupLabel": group_label,
            "isImageModel": is_image_model(current),
            "webToolDefaults": session_web_tool_defaults(),
            **({"imageGeneration": _session_image_options(context, current_id, user, current)} if is_image_model(current) else {}),
        },
        **({"conversation_heading": conversation_heading} if conversation_heading else {}),
        "description": _display_model_description(
            name, _model_value(current, "description")
        ),
        "icon_url": _model_icon_url(current),
        "icon_urls": icon_urls,
        "icon_by_id": icon_by_id,
        **directory_scope,
    }


def _chat_value(chat: object, key: str, default=None):
    if isinstance(chat, dict):
        return chat.get(key, default)
    return getattr(chat, key, default)


def _chat_model_id(chat: object) -> str:
    payload = _chat_value(chat, "chat", {})
    if not isinstance(payload, dict):
        payload = {}
    for key in ("model", "model_id"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    models = payload.get("models")
    if isinstance(models, list):
        for value in models:
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _session_value(session: object, key: str, default=None):
    if isinstance(session, dict):
        return session.get(key, default)
    return getattr(session, key, default)


_WANGH_PROJECT_FOLDER_KEY = "wanglab_project_id"


def _project_folder_marker(folder: object) -> str | None:
    meta = _chat_value(folder, "meta", {})
    if not isinstance(meta, dict):
        return None
    value = meta.get(_WANGH_PROJECT_FOLDER_KEY)
    if value in (None, ""):
        return None
    return str(value).strip() or None


def _find_project_folder(
    user_id: str,
    project_id: object,
    folders: list[object] | None = None,
) -> object | None:
    if project_id in (None, ""):
        return None
    folders = (
        folders
        if folders is not None
        else Folders.get_folders_by_user_id(str(user_id)) or []
    )
    expected = str(project_id)
    return next(
        (folder for folder in folders if _project_folder_marker(folder) == expected),
        None,
    )


def _ensure_project_folder(
    user_id: str,
    project_id: object,
    project_name: object,
    folders: list[object] | None = None,
) -> object | None:
    """Return the native sidebar folder owned by one WangH project.

    Folders created by users are never adopted: WangH marks only its own rows
    with ``meta.wanglab_project_id``.  A name collision receives a short
    workspace suffix so the native folder uniqueness rule remains intact.
    """

    name = str(project_name or "").strip()
    if not name or project_id in (None, ""):
        return None
    folders = (
        folders
        if folders is not None
        else Folders.get_folders_by_user_id(str(user_id)) or []
    )
    expected = str(project_id)
    existing = next(
        (folder for folder in folders if _project_folder_marker(folder) == expected),
        None,
    )
    if existing is not None:
        return existing
    names = {
        str(_chat_value(folder, "name", "")).strip().casefold() for folder in folders
    }
    candidate = name
    if candidate.casefold() in names:
        candidate = f"{name} (workspace)"
        suffix = 2
        while candidate.casefold() in names:
            candidate = f"{name} (workspace {suffix})"
            suffix += 1
    created = Folders.insert_new_folder(
        str(user_id),
        FolderForm(
            name=candidate,
            meta={_WANGH_PROJECT_FOLDER_KEY: int(project_id)},
        ),
    )
    if created is None:
        raise RuntimeError(
            f"Could not create the conversation folder for project {project_id}"
        )
    return created


def _stored_workspace_folder_id(context: DshChatContext) -> str | None:
    folder_id = _chat_value(context.chat, "folder_id")
    if folder_id not in (None, ""):
        return str(folder_id)
    state = _session_value(context.session, "context_state", {})
    if isinstance(state, dict):
        if state.get("workspace_folder_selected") is True:
            return state.get("workspace_folder_id")
        folder_id = state.get("workspace_folder_id")
        if folder_id not in (None, ""):
            return str(folder_id)
    return None


def _workspace_folder_id(
    context: DshChatContext,
    folders: list[object] | None = None,
) -> str | None:
    folder_id = _stored_workspace_folder_id(context)
    if folder_id is not None:
        return folder_id
    state = _session_value(context.session, "context_state", {})
    if isinstance(state, dict) and state.get("workspace_folder_selected") is True:
        return None
    project_id = _session_value(context.session, "project_id")
    root = _find_project_folder(
        str(_session_value(context.session, "user_id") or ""),
        project_id,
        folders,
    )
    root_id = _chat_value(root, "id")
    return str(root_id) if root_id not in (None, "") else None


def _workspace_binding_state(context: DshChatContext) -> tuple[object, ...]:
    """Capture selection before an admission await can refresh file receipts."""
    state = _session_value(context.session, "context_state", {}) or {}
    return (context.harness_session_id, context.workspace_root,
        _session_value(context.session, "project_id"), _stored_workspace_folder_id(context),
        state.get("workspace_folder_selected") is True)


def _select_workspace_folder(
    user_id: str,
    project_id: int | None,
    project_name: object,
    requested_folder_id: object,
) -> tuple[str | None, list[object], int | None]:
    """Resolve one owned Folder and its optional legacy Project binding."""

    folders = Folders.get_folders_by_user_id(str(user_id)) or []
    by_id = {str(_chat_value(folder, "id")): folder for folder in folders}
    if project_id is None:
        if requested_folder_id in (None, ""):
            return None, folders, None
        selected = str(requested_folder_id)
        if selected not in by_id:
            raise ValueError("Folder is not owned by this user")
        return (
            selected,
            folders,
            folder_workspace_bindings(folders)[selected].project_id,
        )
    root = _ensure_project_folder(
        str(user_id), project_id, project_name, folders=folders
    )
    if root is None:
        raise RuntimeError("Workspace folder is unavailable")
    if all(_chat_value(folder, "id") != _chat_value(root, "id") for folder in folders):
        folders.append(root)
        by_id[str(_chat_value(root, "id"))] = root
    selected = str(requested_folder_id or _chat_value(root, "id"))
    directory = folder_workspace_bindings(folders).get(selected)
    if directory is None or directory.project_id != project_id:
        raise ValueError("Workspace folder does not belong to this workspace")
    return selected, folders, project_id


def _library_link(user, chat_id: str) -> dict | None:
    """The Library paper or writing project whose conversation this is."""
    if not ENABLE_LIBRARY:
        return None
    from open_webui.utils.library.service import library_link

    return library_link(str(user.id), chat_id)


def _ephemeral_draft_context(
    user,
    chat_id: str,
    request: Optional[Request],
) -> Optional[DshChatContext]:
    key = (str(user.id), chat_id)
    state = _draft_contexts.get(key)
    query = getattr(request, "query_params", {}) if request is not None else {}
    requested_model = str(query.get("model") or query.get("modelId") or "").strip()
    if state is None:
        if request is None:
            return None
        authorized = _authorized_model_catalog(request, user)
        model_id = _initial_authorized_model_id(request, authorized, requested_model)
        if not model_id:
            raise HTTPException(
                status_code=(
                    status.HTTP_404_NOT_FOUND
                    if requested_model
                    else status.HTTP_409_CONFLICT
                ),
                detail=(
                    "WanglabAI chat model not found"
                    if requested_model
                    else "WanglabAI has no available chat model"
                ),
            )
        model = authorized[model_id]
        raw_project_id = str(query.get("projectId") or "").strip()
        requested_folder_id = str(query.get("folderId") or "").strip() or None
        project_id = None
        project = None
        if raw_project_id:
            try:
                project_id = int(raw_project_id)
            except ValueError as error:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="WanglabAI workspace is invalid",
                ) from error
            project = Projects.get_project_by_id(project_id, str(user.id))
            if project_id <= 0 or project is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="WanglabAI project not found",
                )
        workspace_folder_id = None
        workspace_root = None
        if requested_folder_id is not None:
            try:
                workspace_folder_id, folders, inferred_project_id = _select_workspace_folder(
                    str(user.id), project_id, _chat_value(project, "name"), requested_folder_id
                )
                workspace_root = folder_workspace_bindings(folders)[workspace_folder_id].root
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            if project_id is None and inferred_project_id is not None:
                project_id = inferred_project_id
                if Projects.get_project_by_id(project_id, str(user.id)) is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="WanglabAI project not found",
                    )
        recovering = query.get("recoverSessionId") is not None or query.get("recoverWorkspaceRoot") is not None
        if recovering:
            requested_preset = query.get("recoverAgentPreset")
            if not requested_preset:
                raise HTTPException(status_code=409, detail="WanglabAI conversation mode is unavailable")
            try:
                agent_mode, mode = _agent_mode(user, requested_preset)
            except ValueError as error:
                raise HTTPException(status_code=409, detail="WanglabAI conversation mode is unavailable") from error
        elif _library_link(user, chat_id) is not None:
            agent_mode, mode = _agent_mode(user, "minimal")
        else:
            agent_mode, mode = _default_agent_mode(user)
        workspace_root = conversation_workspace_path(
            project_id, str(user.id), chat_id, workspace_root=workspace_root
        )
        harness_session_id, workspace_root, folder_selected = _ephemeral_draft_recovery_identity(
            user, chat_id, request, project_id, workspace_root
        )
        image_options = None
        if is_image_model(model):
            image_options = (
                _dsh_recovery_image_options(request, model)
                if recovering else _default_image_options(user, model)
            )
        state = {
            "model_id": model_id,
            "protocol": protocol_for_model(model),
            "project_id": project_id,
            "workspace_folder_id": workspace_folder_id,
            "workspace_root": workspace_root,
            # Browser route ids are untrusted; shared workers require a
            # native identity derived from the authenticated owner.
            "harness_session_id": harness_session_id,
            "agent_mode": agent_mode,
            "agent_preset": mode["base"],
            **({"workspace_folder_selected": True} if folder_selected else {}),
            **({"image_options": image_options} if image_options is not None else {}),
        }
        _validate_dsh_recovery_binding(
            request,
            str(state["harness_session_id"]),
            str(state["workspace_root"]),
            str(state["agent_mode"]),
            state.get("image_options"),
        )
        _draft_contexts[key] = state
    elif requested_model and requested_model != str(state["model_id"]):
        authorized = _authorized_model_catalog(request, user)
        model_id = _resolve_authorized_model_id(authorized, str(state["model_id"]))
        if not model_id:
            model_id = _resolve_authorized_model_id(authorized, requested_model)
        if not model_id:
            raise HTTPException(status_code=404, detail="WanglabAI chat model not found")
        state["model_id"] = model_id
        state["protocol"] = protocol_for_model(authorized[model_id])
    state["updated_at"] = time.time()
    model_id = str(state["model_id"])
    session = {
        "id": None,
        "user_id": str(user.id),
        "chat_id": None,
        "harness_session_id": str(state["harness_session_id"]),
        "model_id": model_id,
        "protocol": str(state["protocol"]),
        "project_id": state["project_id"],
        "context_state": {
            "workspace_root": state["workspace_root"],
            "agent_mode": state["agent_mode"],
            "agent_preset": state["agent_preset"],
            **({"workspace_folder_selected": True} if state.get("workspace_folder_selected") is True else {}),
            **({"image_options": state["image_options"]} if "image_options" in state else {}),
            **(
                {"workspace_folder_id": state["workspace_folder_id"]}
                if state.get("workspace_folder_id")
                else {}
            ),
        },
    }
    chat = {
        "id": chat_id,
        "user_id": str(user.id),
        "title": "New Chat",
        "project_id": state["project_id"],
        "folder_id": state.get("workspace_folder_id"),
        "chat": {
            "title": "New Chat",
            "models": [model_id],
            "agentPreset": state["agent_mode"],
            "wangh_surface": "dsh",
            "history": {"messages": {}, "currentId": None},
            "messages": [],
        },
    }
    return DshChatContext(chat_id=chat_id, chat=chat, session=session)


def _ephemeral_draft_recovery_identity(
    user, chat_id: str, request: Request, project_id: int | None, workspace_root: str,
) -> tuple[str, str, bool]:
    """Reconstruct an owned native header while retaining the selected filing folder."""

    canonical = _workspace_harness_session_id(str(user.id), chat_id, project_id, workspace_root=workspace_root)
    query = request.query_params
    expected_session = query.get("recoverSessionId")
    expected_root = query.get("recoverWorkspaceRoot")
    if expected_session is None and expected_root is None:
        return canonical, workspace_root, False
    if expected_session == canonical and expected_root == workspace_root:
        return canonical, workspace_root, False
    # A folder selection keeps the original native header, even when its
    # execution folder/project changes. Only roots already owned by this user
    # may reconstruct that header; arbitrary client-supplied roots are refused.
    candidates = {(None, conversation_workspace_path(None, str(user.id), chat_id))}
    folders = Folders.get_folders_by_user_id(str(user.id)) or []
    for directory in folder_workspace_bindings(folders).values():
        candidates.add((directory.project_id, directory.root))
        if directory.project_id is not None:
            candidates.add((directory.project_id, project_workspace_path(directory.project_id)))
    for original_project, original_root in candidates:
        if original_root != expected_root:
            continue
        if original_project is not None and Projects.get_project_by_id(original_project, str(user.id)) is None:
            continue
        identity = _workspace_harness_session_id(str(user.id), chat_id, original_project, workspace_root=original_root)
        if identity == expected_session:
            return identity, original_root, True
    raise HTTPException(status_code=409, detail="WanglabAI conversation binding changed")


def _validate_dsh_recovery_binding(
    request: Optional[Request], session_id: str, workspace_root: str,
    agent_preset: str | None = None, image_options: dict | None = None,
) -> None:
    """Recover only the resident browser's existing native identity and cwd."""

    query = getattr(request, "query_params", {}) if request is not None else {}
    expected_session = query.get("recoverSessionId")
    expected_root = query.get("recoverWorkspaceRoot")
    if expected_session is None and expected_root is None:
        return
    if expected_session != session_id or expected_root != workspace_root:
        raise HTTPException(status_code=409, detail="WanglabAI conversation binding changed")
    expected_preset = query.get("recoverAgentPreset")
    if expected_preset is not None and expected_preset != agent_preset:
        raise HTTPException(status_code=409, detail="WanglabAI conversation mode changed")
    if query.get("recoverImageGeneration") is not None:
        if _dsh_recovery_image_options(request) != image_options:
            raise HTTPException(status_code=409, detail="WanglabAI conversation image settings changed")


def _dsh_recovery_image_options(request: Request, model: dict | None = None) -> dict:
    """Validate the resident image selection with the existing model contract."""
    from open_webui.utils.image_generation import normalize_image_options

    raw = request.query_params.get("recoverImageGeneration")
    try:
        if not isinstance(raw, str) or len(raw) > 256:
            raise ValueError("Missing image selection")
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) != {"resolution", "aspectRatio"}:
            raise ValueError("Invalid image selection")
        normalized = normalize_image_options(value, model=model)
        if normalized != value:
            raise ValueError("Image selection changed")
        return normalized
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=409, detail="WanglabAI conversation image settings are unavailable") from error


def _update_ephemeral_draft(
    user_id: str,
    chat_id: str,
    **values: object,
) -> bool:
    state = _draft_contexts.get((str(user_id), chat_id))
    if state is None:
        return False
    state.update(values)
    state["updated_at"] = time.time()
    return True


def _json_script_value(value: object) -> str:
    """Serialize a bootstrap value without allowing ``</script>`` injection."""

    return (
        json.dumps(value, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _load_authorized_model(request: Request, user, model_id: str) -> dict:
    """Load one model from WangH's configured catalog and enforce access."""
    if not model_id or model_id not in _managed_model_catalog(request):
        raise ValueError("WanglabAI chat model is unavailable")
    model = _authorized_model_catalog(request, user).get(model_id)
    if model is None:
        raise PermissionError("WanglabAI model is not available to this user")
    return model


def _resolve_chat_context(
    user,
    chat_id: str,
    request: Optional[Request] = None,
    *,
    metadata: object | None = None,
) -> DshChatContext:
    """Resolve an owned chat or a non-persistent browser draft.

    ``metadata`` is an optional owned row fetched by a caller that already
    performed the ownership check (the history importer is one such caller).
    Reusing it keeps the native open path to one metadata query while the
    normal callers retain the existing lookup and ownership boundary.
    """

    if metadata is not None and (
        str(_chat_value(metadata, "id", "")) != str(chat_id)
        or str(_chat_value(metadata, "user_id", "")) != str(user.id)
    ):
        raise HTTPException(status_code=404, detail="WanglabAI chat not found")
    _cleanup_expired_dsh_drafts()
    if _is_dsh_draft_id(chat_id) and (str(user.id), chat_id) in _draft_contexts:
        ephemeral = _ephemeral_draft_context(user, chat_id, request)
        if ephemeral is not None:
            return ephemeral
    chat = (
        metadata
        if metadata is not None
        else Chats.get_chat_metadata_by_id_and_user_id(chat_id, str(user.id))
    )
    draft = False
    if chat is None and _is_dsh_draft_id(chat_id):
        owner_id = Chats.get_chat_owner_id(chat_id)
        if owner_id is not None and str(owner_id) != str(user.id):
            raise HTTPException(status_code=404, detail="WanglabAI chat not found")
        draft = True
        session = Agents.get_draft_session_by_route_id(chat_id, str(user.id))
        if session is None:
            ephemeral = _ephemeral_draft_context(user, chat_id, request)
            if ephemeral is not None:
                return ephemeral
        if session is not None and _session_value(session, "chat_id") is not None:
            chat = Chats.get_chat_metadata_by_id_and_user_id(
                str(_session_value(session, "chat_id")), str(user.id)
            )
            draft = chat is None
        if chat is None and session is not None:
            model_id = str(_session_value(session, "model_id") or "").strip()
            context_state = _session_value(session, "context_state", {})
            chat = {
                "id": chat_id,
                "user_id": str(user.id),
                "title": "New Chat",
                "project_id": _session_value(session, "project_id"),
                "folder_id": (
                    context_state.get("workspace_folder_id")
                    if isinstance(context_state, dict)
                    else None
                ),
                "chat": {
                    "title": "New Chat",
                    "models": [model_id] if model_id else [],
                    "wangh_surface": "dsh",
                    "history": {"messages": {}, "currentId": None},
                    "messages": [],
                },
            }
    if chat is None or str(_chat_value(chat, "user_id", "")) != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WanglabAI chat not found",
        )
    if not draft and not has_explicit_dsh_binding(_chat_value(chat, "chat", {})):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="OpenWebUI chat is not managed by DSH",
        )
    session = (
        Agents.get_draft_session_by_route_id(chat_id, str(user.id))
        if draft
        else Agents.get_session_by_chat(chat_id, user.id)
    )
    if session is None and request is not None:
        model_id = _chat_model_id(chat)
        if model_id:
            try:
                authorized = _authorized_model_catalog(request, user)
                if not draft and model_id not in authorized:
                    # A saved chat keeps its history when its model was removed:
                    # reopen it on the alias of the same native model, else the default.
                    model_id = (
                        _resolve_authorized_model_id(authorized, model_id)
                        or _initial_authorized_model_id(request, authorized)
                        or model_id
                    )
                model = authorized.get(model_id)
                if model is None:
                    raise PermissionError("WanglabAI chat model is unavailable")
                chat_payload = _chat_value(chat, "chat", {})
                candidate_preset = None
                if isinstance(chat_payload, dict):
                    candidate_preset = chat_payload.get("agentPreset")
                if candidate_preset is None or not str(candidate_preset).strip():
                    agent_mode, mode = _default_agent_mode(user)
                else:
                    agent_mode, mode = _agent_mode(user, candidate_preset)
                workspace = Agents.get_or_create_workspace(
                    workspace_id=workspace_key(user.id),
                    user_id=user.id,
                    terminal_id=AGENT_DEFAULT_TERMINAL_ID or None,
                    policy_id=AGENT_TERMINAL_POLICY_ID,
                    project_id=_chat_value(chat, "project_id"),
                    quota_bytes=AGENT_WORKSPACE_QUOTA_BYTES,
                    cpu_limit=str(AGENT_USER_CPU_CORES),
                    memory_limit=str(AGENT_USER_MEMORY_BYTES),
                )
                session = Agents.get_or_create_session(
                    user_id=user.id,
                    chat_id=chat_id,
                    harness_session_id=chat_id,
                    model_id=model_id,
                    protocol=protocol_for_model(model),
                    workspace_id=workspace.id,
                    project_id=_chat_value(chat, "project_id"),
                    harness_worker_url=select_harness_worker(chat_id),
                    agent_preset=mode["base"],
                    agent_mode=agent_mode,
                )
                if getattr(request.app.state, "enable_library", False):
                    from open_webui.utils.library.tools import initialize_library_session_context

                    session = initialize_library_session_context(str(user.id), chat_id, session)
                    from open_webui.utils.library.writing_tools import initialize_writing_session_context

                    session = initialize_writing_session_context(str(user.id), chat_id, session)
            except PermissionError as error:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="WanglabAI chat model not found",
                ) from error
            except ValueError as error:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="WanglabAI chat model is not configured",
                ) from error
            except Exception as error:
                log.warning(
                    "Could not initialize DSH chat session %s: %s", chat_id, error
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="WanglabAI chat session is unavailable",
                ) from error
    if session is None or not _session_value(session, "harness_session_id"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WanglabAI chat session is not initialized",
        )
    writing_project = ((_chat_value(chat, "meta", {}) or {}).get("library") or {}).get("project_id")
    if ENABLE_LIBRARY and writing_project and (_session_value(session, "context_state", {}) or {}).get("writing") != {"project_id": writing_project}:
        from open_webui.utils.library.writing_tools import initialize_writing_session_context

        session = initialize_writing_session_context(str(user.id), chat_id, session)
    chat_project_id = _chat_value(chat, "project_id")
    if _session_value(session, "project_id") != chat_project_id:
        try:
            rebound = Agents.bind_session_to_project(
                _session_value(session, "id"),
                user_id=user.id,
                project_id=chat_project_id,
            )
            if rebound is not None:
                session = rebound
        except Exception:
            log.warning(
                "Could not sync DSH chat project binding %s", chat_id, exc_info=True
            )
    return DshChatContext(chat_id=str(chat_id), chat=chat, session=session)


async def _materialize_dsh_draft(
    context: DshChatContext,
    user,
    model_id: str,
) -> DshChatContext:
    """Persist a draft as a sidebar chat at first prompt admission."""

    if not _is_dsh_draft_id(context.chat_id):
        return context
    key = (str(user.id), context.chat_id)
    lock = _draft_materialization_locks.setdefault(key, asyncio.Lock())
    async with lock:
        existing = Chats.get_chat_metadata_by_id_and_user_id(context.chat_id, str(user.id))
        if existing is None:
            if _session_value(context.session, "chat_id") is not None:
                # A saved conversation can also have a draft-shaped URL. A late
                # prompt for it cannot recreate the row after a concurrent DELETE.
                raise HTTPException(404, "WanglabAI chat not found")
            project_id = _session_value(context.session, "project_id")
            project = (
                Projects.get_project_by_id(project_id, str(user.id))
                if project_id is not None
                else None
            )
            if project_id is not None and project is None:
                raise RuntimeError("WanglabAI project not found")
            workspace_folder_id, _, _ = _select_workspace_folder(
                str(user.id),
                int(project_id) if project_id is not None else None,
                _chat_value(project, "name"),
                _stored_workspace_folder_id(context),
            )
            link = _library_link(user, context.chat_id)
            chat_folder_id = workspace_folder_id
            if link is not None and ENABLE_LIBRARY:
                from open_webui.utils.library import workspace as lib_workspace
                from open_webui.internal.db import get_db as _get_db
                from open_webui.models.library import LibraryPaper
                with _get_db() as _db:
                    if "paper_id" in link:
                        paper_folder = _db.query(LibraryPaper.folder_id).filter_by(
                            id=link["paper_id"], user_id=str(user.id)
                        ).scalar()
                        chat_folder_id = paper_folder or lib_workspace.ensure_library_folder(_db, str(user.id)).id
                    else:
                        chat_folder_id = lib_workspace.ensure_library_folder(_db, str(user.id)).id
                    _db.commit()
            payload = {
                "title": "New Chat",
                "models": [model_id],
                "params": {},
                "agentPreset": _session_agent_mode(context),
                "wangh_surface": "dsh",
                "history": {"messages": {}, "currentId": None},
                "messages": [],
                "tags": [],
                "timestamp": int(time.time() * 1000),
            }
            created_here = False
            try:
                inserted = Chats.insert_new_chat(
                    str(user.id),
                    ChatForm(
                        chat=payload,
                        folder_id=chat_folder_id,
                        project_id=project_id,
                    ),
                    chat_id=context.chat_id,
                    meta={"library": link} if link is not None else None,
                )
                created_here = inserted is not None and existing is None
                bound = Agents.bind_draft_session_to_chat(
                    context.harness_session_id,
                    chat_id=context.chat_id,
                    user_id=str(user.id),
                    project_id=project_id,
                    **({"workspace_folder_selected": True} if
                        (_session_value(context.session, "context_state", {}) or {}).get("workspace_folder_selected") is True else {}),
                )
                if bound is None:
                    raise RuntimeError("WanglabAI draft session disappeared")
            except Exception:
                # Chat and Agent tables use independent model helpers. If the
                # second write fails, compensate the first one so a failed
                # prompt cannot leave a sidebar row or an unbound session.
                removed_draft = Agents.delete_draft_session(
                    context.harness_session_id,
                    user_id=str(user.id),
                )
                bound_session = Agents.get_session_by_chat(
                    context.chat_id,
                    str(user.id),
                )
                if created_here and (removed_draft or bound_session is None):
                    Chats.delete_chat_by_id_and_user_id(
                        context.chat_id,
                        str(user.id),
                    )
                raise
        _draft_contexts.pop((str(user.id), context.chat_id), None)
        return _resolve_chat_context(user, context.chat_id)


def _rpc_response(rpc_id: object, result: dict) -> Response:
    """Build a DSH server-response envelope without importing its Node code."""

    correlation = str(rpc_id or "wangh-invalid-rpc")
    body = {
        "type": "server-response",
        "rpcId": correlation,
        "result": result,
    }
    return Response(
        content=json.dumps(body, ensure_ascii=True, separators=(",", ":")),
        status_code=status.HTTP_200_OK,
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def _rpc_ok(rpc_id: object, value: dict) -> Response:
    return _rpc_response(rpc_id, {"ok": True, "value": value})


def _rpc_error(
    rpc_id: object,
    *,
    code: str,
    message: str,
    details: Optional[dict] = None,
) -> Response:
    return _rpc_response(
        rpc_id,
        {
            "ok": False,
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
            },
        },
    )


def _model_for_chat(
    request: Request, user, context: DshChatContext
) -> tuple[str, dict]:
    """Resolve and authorize the model persisted on the WangH session/chat."""

    model_id = str(_session_value(context.session, "model_id") or "").strip()
    if not model_id:
        model_id = _chat_model_id(context.chat)
    authorized = _authorized_model_catalog(request, user)
    model_id = _resolve_authorized_model_id(authorized, model_id)
    model = authorized.get(model_id)
    if model is None:
        raise PermissionError("WanglabAI chat model is unavailable")
    return model_id, model


def _model_value(model: dict, key: str, default=None):
    """Read public catalog metadata through WangH's normalized model layers."""

    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
    openai = model.get("openai") if isinstance(model.get("openai"), dict) else {}
    sources = (model, info, meta, openai)
    for source in sources:
        value = source.get(key)
        if value is not None:
            return value
    for source in sources:
        for namespace in ("dsh", "dshProfile", "dsh_profile"):
            nested = source.get(namespace)
            if not isinstance(nested, dict):
                continue
            value = nested.get(key)
            if value is not None:
                return value
    return default


def _user_settings_dict(user) -> dict:
    """Return a detached JSON-compatible view of one user's settings."""

    value = getattr(user, "settings", None)
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    return dict(value) if isinstance(value, dict) else {}


def _reasoning_effort_preferences(user) -> dict[str, str]:
    """Read the per-user, per-model effort memory without a process global."""

    wangh = _user_settings_dict(user).get("wangh")
    if not isinstance(wangh, dict):
        return {}
    raw = wangh.get("reasoning_efforts")
    if not isinstance(raw, dict):
        return {}
    return {
        str(model_id): str(effort).strip()
        for model_id, effort in raw.items()
        if str(model_id).strip() and isinstance(effort, str) and effort.strip()
    }


def _remember_image_resolution(user, resolution: str) -> None:
    saved = Users.update_wangh_image_resolution_by_id(str(user.id), resolution)
    if saved is None:
        raise RuntimeError("WangH image preference owner is unavailable")
    try:
        user.settings = saved.settings
    except (AttributeError, TypeError):
        # Immutable authentication views read the persisted value on the next request.
        pass


def _remember_reasoning_effort(user, model_id: str, effort: object) -> dict[str, str]:
    """Persist one selection and refresh the current request's user view."""

    user_id = str(getattr(user, "id", "")).strip()
    model_key = str(model_id or "").strip()
    if not user_id or not model_key:
        return _reasoning_effort_preferences(user)
    normalized = str(effort or "").strip()
    saved = Users.update_wangh_reasoning_effort_by_id(
        user_id,
        model_key,
        normalized or None,
    )
    if saved is None:
        raise RuntimeError("WangH reasoning preference owner is unavailable")
    saved_settings = getattr(saved, "settings", None)
    if saved_settings is not None:
        try:
            setattr(user, "settings", saved_settings)
        except (AttributeError, TypeError):
            # Some authentication adapters expose an immutable user view. The
            # returned preferences still let the committing caller avoid a
            # stale read; later requests load the stored settings normally.
            pass
    return _reasoning_effort_preferences(saved)


def _model_tags(model: dict) -> list[str]:
    """Normalize OpenWebUI administrator tags for DSH grouping labels."""

    return model_display_tags(model)


def _display_model_description(model_name: str, value: object) -> str | None:
    """Avoid repeating a model name in the compact selector description."""

    if not isinstance(value, str):
        return None
    description = value.strip()
    if not description or description.casefold() == model_name.casefold():
        return None
    # Admin descriptions often start with "<model>:" or "<model> -" after
    # being copied from the model page. Remove that redundant prefix only.
    prefix = re.compile(rf"^{re.escape(model_name)}\s*[:\-|]\s*", re.I)
    description = prefix.sub("", description).strip()
    return description or None


def _model_connection_directory(
    request: Request,
) -> tuple[object, dict, dict[str, tuple[list[dict], bool]]]:
    """Parse each configured provider directory once for one catalog pass."""

    app_config = getattr(getattr(request.app, "state", None), "config", None)
    base_urls = getattr(app_config, "OPENAI_API_BASE_URLS", ()) or ()
    api_configs = getattr(app_config, "OPENAI_API_CONFIGS", {}) or {}
    if not isinstance(base_urls, (list, tuple)) or not isinstance(api_configs, dict):
        return (), {}, {}
    prepared: dict[str, tuple[list[dict], bool]] = {}
    for index, connection in api_configs.items():
        if not isinstance(connection, dict):
            continue
        prepared[str(index)] = (
            build_connection_model_entries(connection),
            has_configured_connection_models(connection),
        )
    return base_urls, api_configs, prepared


def _enabled_model_connection(
    request: Request,
    model: dict,
    *,
    directory: tuple[object, dict, dict[str, tuple[list[dict], bool]]] | None = None,
) -> Optional[dict]:
    """Return the enabled OpenWebUI connection backing one normalized model.

    ``get_all_models`` normally annotates a managed row with ``urlIdx``.  A
    persisted administrator row can predate that annotation, however (or use
    the provider id while the connection stores a display alias).  Resolve
    those rows against the enabled connection's parsed ``model_ids`` as a
    compatibility path so an otherwise valid managed model is not silently
    omitted from DSH.
    """

    raw_index = _model_value(model, "urlIdx")
    has_explicit_index = raw_index not in (None, "") and not isinstance(raw_index, bool)
    if isinstance(raw_index, bool):
        index = -1
    else:
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            index = -1
    if directory is None:
        directory = _model_connection_directory(request)
    base_urls, api_configs, prepared_connections = directory

    def model_key(value: object) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

    requested = {
        model_key(model.get("id")),
        model_key(model.get("name")),
        model_key(_model_value(model, "base_model_id")),
        # Runtime annotations can come from an obsolete discovery alias.
        # Only a persisted administrator mapping may add another identity.
        model_key(_model_value({"info": model.get("info")}, "catalogModelId")),
    }
    requested.discard("")

    def entry_for_model(
        index_value: object, connection: dict
    ) -> tuple[Optional[dict], bool]:
        prepared = prepared_connections.get(str(index_value))
        if prepared is None:
            prepared = (
                build_connection_model_entries(connection),
                has_configured_connection_models(connection),
            )
        entries, has_model_map = prepared
        for entry in entries:
            candidates = {
                model_key(entry.get("id")),
                model_key(entry.get("display_name")),
                model_key(entry.get("model")),
                model_key(entry.get("instant_model")),
                model_key(entry.get("think_model")),
            }
            candidates.discard("")
            if requested.intersection(candidates):
                return entry, has_model_map
        return None, has_model_map

    def usable(
        index_value: object,
        connection: object,
        *,
        allow_unmatched: bool = False,
    ) -> Optional[dict]:
        try:
            connection_index = int(index_value)
        except (TypeError, ValueError):
            return None
        if connection_index < 0 or connection_index >= len(base_urls):
            return None
        if not str(base_urls[connection_index] or "").strip():
            return None
        if not isinstance(connection, dict) or connection.get("enable", True) is False:
            return None
        entry, has_model_map = entry_for_model(index_value, connection)
        if requested and has_model_map and entry is None:
            return None
        if requested and not has_model_map and not allow_unmatched:
            return None
        result = {**connection, "urlIdx": connection_index}
        if entry is not None:
            result["_configured_model_entry"] = entry
        return result

    # Prefer the annotation from get_all_models when it points at a usable
    # connection, then fall back to alias matching across enabled connections.
    if index >= 0:
        indexed_connection = api_configs.get(str(index), {})
        result = usable(index, indexed_connection, allow_unmatched=True)
        if result is not None:
            return result
        # Provider migration can move an administrator model out of an enabled
        # connection's explicit model map while the model-page row retains its
        # old urlIdx. In that one case the map is more current than the stale
        # annotation, so continue to exact-alias matching below. Disabled,
        # missing, and unscoped indexed connections remain fail-closed.
        indexed_entry, indexed_has_model_map = entry_for_model(
            index, indexed_connection
        )
        moved_from_indexed_map = (
            isinstance(indexed_connection, dict)
            and indexed_connection.get("enable", True) is not False
            and index < len(base_urls)
            and bool(str(base_urls[index] or "").strip())
            and indexed_has_model_map
            and indexed_entry is None
        )
        if has_explicit_index and not moved_from_indexed_map:
            return None
    elif has_explicit_index:
        return None
    for candidate_index, connection in api_configs.items():
        result = usable(candidate_index, connection)
        if result is not None:
            return result
    return None


def _managed_model_state_candidates(
    request: Request,
    directory: tuple[object, dict, dict[str, tuple[list[dict], bool]]],
) -> list[tuple[str, dict]]:
    """Use persisted administrator rows, never stale provider/Redis metadata.

    The enclosing short-lived cache bounds database reads across requests.
    Every process rereads the same rows after expiry, including deletions and
    permission changes, without depending on provider discovery.
    """

    candidates = []
    for row in Models.get_all_models():
        try:
            info = row.model_dump()
        except AttributeError:
            info = dict(row) if isinstance(row, dict) else {}
        if not isinstance(info, dict):
            continue
        model_id = str(info.get("id") or "").strip()
        if not model_id:
            continue
        candidate = {
            "id": model_id,
            "name": str(info.get("name") or model_id),
            "info": info,
            # Keep the same marker used by get_all_models for custom rows;
            # duplicate provider-only aliases can then be removed uniformly.
            "preset": info.get("base_model_id") is None,
        }
        if info.get("base_model_id") not in (None, ""):
            candidate["base_model_id"] = info["base_model_id"]
        candidates.append((model_id, candidate))
    return candidates


def _managed_model_catalog(request: Request) -> dict[str, dict]:
    """Return active administrator-managed chat and drawing models."""

    # HTML and Remote projection reads run in workers. Keep the existing
    # short-lived catalog fill and explicit invalidation atomic across them.
    with _managed_model_catalog_lock:
        return _read_managed_model_catalog(request)


def _read_managed_model_catalog(request: Request) -> dict[str, dict]:
    global _managed_model_catalog_cache, _managed_model_catalog_generation
    # A Remote WebSocket carries many reads and outlives the shared cache TTL.
    request_state = None if isinstance(request, WebSocket) else getattr(request, "state", None)
    cached = (
        getattr(request_state, "_wangh_managed_model_catalog", None)
        if request_state is not None
        else None
    )
    if isinstance(cached, dict):
        return cached

    state_token = getattr(request.app, "state", None)
    from open_webui.utils.model_cache import model_connection_cache_key

    connection_key = model_connection_cache_key(request)
    # Read the generation before the rows: a write committed during the rebuild
    # advances it, so the next read discards this fill.
    generation = _shared_model_catalog_generation()
    ttl = (
        _MANAGED_MODEL_CATALOG_SHARED_CACHE_SECONDS
        if generation is not None
        else _MANAGED_MODEL_CATALOG_CACHE_SECONDS
    )
    now = time.monotonic()
    if _managed_model_catalog_cache is not None:
        cached_state, cached_connections, cached_at, cached_catalog = _managed_model_catalog_cache
        if (
            cached_state is state_token
            and cached_connections == connection_key
            and generation == _managed_model_catalog_generation
            and now - cached_at < ttl
        ):
            if request_state is not None:
                setattr(request_state, "_wangh_managed_model_catalog", cached_catalog)
            return cached_catalog

    connection_directory = _model_connection_directory(request)
    items = _managed_model_state_candidates(request, connection_directory)
    managed: dict[str, dict] = {}
    for configured_id, candidate in items:
        if not isinstance(candidate, dict):
            continue
        model_id = str(candidate.get("id") or configured_id or "").strip()
        info = candidate.get("info")
        if (
            not model_id
            or not isinstance(info, dict)
            or str(info.get("id") or "").strip() != model_id
        ):
            continue
        try:
            model = {**candidate, "id": model_id}
            connection = _enabled_model_connection(
                request, model, directory=connection_directory
            )
            if connection is None:
                continue
            # The connection owns the wire contract. Replace stale model-page
            # metadata rather than letting a renamed model imply a protocol.
            model = {
                **model,
                "urlIdx": connection["urlIdx"],
                "api_type": str(connection.get("api_type") or "").strip(),
            }
            configured_entry = connection.get("_configured_model_entry")
            if isinstance(configured_entry, dict):
                if info.get("base_model_id") is None:
                    model["name"] = configured_entry["name"]
                # The configured connection owns native model identity and
                # limits, including after a model mapping has been edited.
                for key in (
                    "catalogModelId",
                    "provider_family",
                    "catalogProvider",
                    "contextWindow",
                    "maxTokens",
                ):
                    if key == "catalogModelId" and not configured_entry.get("model"):
                        continue
                    if key != "catalogModelId" and not configured_entry.get(key):
                        continue
                    if key == "catalogModelId":
                        model[key] = configured_entry["model"]
                    elif key == "provider_family":
                        model[key] = configured_entry.get("provider_family")
                    elif key == "catalogProvider":
                        model[key] = configured_entry.get("catalogProvider")
                    else:
                        model[key] = configured_entry.get(key)
            if is_web_tool_model(model):
                continue
            # The DSH directory is not a projection of every legacy provider
            # row.  A model with an explicit protocol that WangH cannot
            # relay must stay out of the conversational picker until an
            # administrator configures a supported DSH adapter.
            if not is_image_model(model):
                protocol_for_model(model)
        except (PermissionError, ValueError):
            continue
        managed[model_id] = model
    aliases: dict[tuple[str, str], list[str]] = {}
    for model_id, model in managed.items():
        identity = _model_catalog_identity(model_id, model)
        if (
            identity is not None
            and _model_value(model, "is_active") is not False
            and _model_value(model, "hidden") is not True
        ):
            aliases.setdefault(identity, []).append(model_id)
    # Select the row edited by the Models page before applying visibility.
    # Otherwise hiding a native row exposes an older, public alias of it.
    managed = {
        model_id: model
        for model_id, model in _dedupe_model_aliases(managed).items()
        if _model_value(model, "is_active") is not False
        and _model_value(model, "hidden") is not True
    }
    # Retain known IDs for restored browser drafts after canonical deduplication.
    # They resolve only through the surviving row's current access controls.
    for model in managed.values():
        identity = _model_catalog_identity(model["id"], model)
        model["_wangh_alias_ids"] = tuple(aliases.get(identity, ()))
    _managed_model_catalog_cache = (state_token, connection_key, now, managed)
    _managed_model_catalog_generation = generation
    if request_state is not None:
        setattr(request_state, "_wangh_managed_model_catalog", managed)
    return managed


def _authorized_model_catalog(
    request: Request, user, *, include_images: bool = True
) -> dict[str, dict]:
    """Return the user's visible, authorized model routes."""

    request_state = None if isinstance(request, WebSocket) else getattr(request, "state", None)
    user_id = str(getattr(user, "id", ""))
    cache_key = (user_id, include_images)
    cache = (
        getattr(request_state, "_wangh_authorized_model_catalogs", None)
        if request_state is not None
        else None
    )
    if isinstance(cache, dict) and cache_key in cache:
        return cache[cache_key]

    managed = _managed_model_catalog(request)
    # The managed fill above is the only one that read a fresh generation; reuse
    # the user's filtered view while that exact fill is current.
    shared = _authorized_model_catalog_cache.get(cache_key)
    ttl = (_MANAGED_MODEL_CATALOG_SHARED_CACHE_SECONDS if _managed_model_catalog_generation is not None
           else _MANAGED_MODEL_CATALOG_CACHE_SECONDS)
    if shared is not None and shared[0] == id(managed) and time.monotonic() - shared[1] < ttl:
        authorized = shared[2]
        if request_state is not None:
            if not isinstance(cache, dict):
                cache = {}
                setattr(request_state, "_wangh_authorized_model_catalogs", cache)
            cache[cache_key] = authorized
        return authorized
    filtered = get_filtered_models(
        [model for model in managed.values() if include_images or not is_image_model(model)],
        user,
    )
    authorized = _dedupe_model_aliases(
        {
            model_id: managed[model_id]
            for model in filtered
            if isinstance(model, dict)
            and (model_id := str(model.get("id") or "").strip()) in managed
        }
    )
    if request_state is not None:
        if not isinstance(cache, dict):
            cache = {}
            setattr(request_state, "_wangh_authorized_model_catalogs", cache)
        cache[cache_key] = authorized
    if len(_authorized_model_catalog_cache) > 4096:
        _authorized_model_catalog_cache.clear()
    _authorized_model_catalog_cache[cache_key] = (id(managed), time.monotonic(), authorized)
    return authorized


def _resolve_authorized_model_id(authorized: dict[str, dict], model_id: str) -> str:
    if model_id in authorized:
        return model_id
    if not model_id:
        return ""
    matches = [
        configured_id
        for configured_id, model in authorized.items()
        if _dsh_catalog_model_id(configured_id, model) == model_id
        or model_id in model.get("_wangh_alias_ids", ())
    ]
    return matches[0] if len(matches) == 1 else ""


def _initial_authorized_model_id(
    request: Request,
    authorized: dict[str, dict],
    requested_model: str = "",
) -> str:
    """Resolve a new draft model before detached model discovery completes."""

    requested_model = str(requested_model or "").strip()
    if requested_model:
        return _resolve_authorized_model_id(authorized, requested_model)

    configured = getattr(
        getattr(getattr(request, "app", None), "state", None), "config", None
    )
    defaults = getattr(configured, "DEFAULT_MODELS", None)
    if isinstance(defaults, str):
        candidates = defaults.split(",")
    elif isinstance(defaults, (list, tuple)):
        candidates = defaults
    else:
        candidates = ()
    for candidate in candidates:
        model_id = str(candidate or "").strip()
        resolved = _resolve_authorized_model_id(authorized, model_id)
        if resolved:
            return resolved
    return next(iter(authorized), "")


def _model_catalog_identity(model_id: str, model: dict) -> tuple[str, str] | None:
    """Return the provider/native id used to detect duplicate admin aliases."""

    native_id = _catalog_model_id(model, model_id).strip().casefold()
    provider = str(
        _dsh_catalog_provider(model) or f"connection:{model.get('urlIdx', '')}"
    ).strip().casefold()
    if not native_id or not provider:
        return None
    return provider, native_id


def _generic_model_alias(model_id: str, model: dict) -> bool:
    """Identify a provider-only display alias when a precise row also exists."""

    name = str(model.get("name") or model_id).strip().casefold()
    provider = str(_model_value(model, "provider_family") or "").strip().casefold()
    provider = re.sub(r"[^a-z0-9]+", " ", provider).strip()
    generic = {value for value in (provider, provider.replace(" ", "")) if value}
    # DeepSeek is the historical spelling used by the stale preset row.
    generic.update({"deepseek", "deep seek"})
    return name in generic


def _dedupe_model_aliases(models: dict[str, dict]) -> dict[str, dict]:
    """Keep one administrator row per real provider/model identity.

    OpenWebUI may retain a preset such as ``Deepseek`` alongside the explicit
    ``Deepseek v4 flash`` row.  Both route to the same native model, so exposing
    both creates ambiguous selection and avatar provenance. Prefer a precise,
    non-preset administrator row while retaining distinct native ids.
    """

    selected: dict[tuple[str, str], tuple[tuple, str, dict]] = {}
    passthrough: dict[str, dict] = {}
    for model_id, model in models.items():
        identity = _model_catalog_identity(model_id, model)
        if identity is None:
            passthrough[model_id] = model
            continue
        rank = (
            0 if str(model_id).casefold() == identity[1] else 1,
            0 if not _model_value(model, "base_model_id") else 1,
            1 if _generic_model_alias(model_id, model) else 0,
            1 if not _model_tags(model) else 0,
            str(model_id).casefold(),
        )
        current = selected.get(identity)
        if current is None or rank < current[0]:
            selected[identity] = (rank, model_id, model)
    # A few older OpenWebUI rows do not retain ``catalogModelId`` even though
    # their connection/model map resolves to the same provider.  Once a
    # precise model exists for that provider, a provider-only preset such as
    # ``Deepseek`` is still an ambiguous selector and must not leak through as
    # a passthrough row.  Keep standalone custom rows intact.
    precise_providers = {
        identity[0]
        for identity, (_rank, _model_id, model) in selected.items()
        if not _generic_model_alias(_model_id, model)
    }
    result = {
        model_id: model
        for model_id, model in passthrough.items()
        if not (
            _generic_model_alias(model_id, model)
            and str(_dsh_catalog_provider(model) or "").strip().casefold()
            in precise_providers
        )
    }
    for _identity, (_rank, model_id, model) in selected.items():
        result[model_id] = model
    return result


def _dsh_catalog_provider(model: dict) -> Optional[str]:
    """Return the installed DSH provider named by one model-page row.

    This is an identity mapping only.  It never describes or translates a
    reasoning effort; the provider adapter remains the sole source of that
    metadata and its validation.
    """

    provider = _catalog_provider_for_model(model, include_image=True)
    # Preserve the historical browser route; native capability lookup and
    # request dispatch use the same canonical resolver below.
    return "deepseek-official" if provider == "deepseek" else provider


def _pi_ai_catalog_provider(model: dict) -> Optional[str]:
    """Return the installed pi-ai catalog route used for capability lookup."""

    return _catalog_provider_for_model(model)


def _dsh_catalog_model_id(model_id: str, model: dict) -> str:
    """Return the native DSH id behind one model-page display alias."""

    return _catalog_model_id(model, model_id)


async def _resolve_scoped_surface_context(
    request: Request,
    user,
    chat_id: str,
) -> DshChatContext:
    """Keep catalog resolution off the event loop, retaining the warm draft fast path."""

    query = getattr(request, "query_params", {})
    requested_model = str(query.get("model") or query.get("modelId") or "").strip()
    draft = _draft_contexts.get((str(user.id), chat_id))
    if isinstance(draft, dict) and (
        not requested_model or requested_model == str(draft.get("model_id", ""))
    ):
        return _resolve_chat_context(user, chat_id, request)
    return await asyncio.to_thread(_resolve_chat_context, user, chat_id, request)


def _public_dsh_group_name(model_id: str, model: dict) -> str:
    """Return the stable selector group derived from the admin model tag."""

    label = model_group_name(model)
    return f"wanglab-group-{quote(label.casefold(), safe='')}"


def _dsh_model_matches(
    provider: object,
    wire_model_id: object,
    model_id: str,
    model: dict,
) -> bool:
    provider_id = str(provider or "").strip().lower()
    wire_id = str(wire_model_id or "").strip()
    alias_ids = model.get("_wangh_alias_ids", ())
    if wire_id not in {model_id, _dsh_catalog_model_id(model_id, model), *alias_ids}:
        return False
    expected = _dsh_catalog_provider(model)
    if provider_id in {managed_dsh_provider_name(identity) for identity in (model_id, *alias_ids)}:
        return True
    if not expected:
        return True
    expected = expected.lower()
    # A run-scoped route is a deliberate DSH alias route. Its model id is
    # still authoritative, so provider identity is not used to reject it.
    if provider_id.startswith("wanglab-run-") or provider_id in {
        "wangh",
        "wanglab-openwebui",
        "",
    }:
        return True
    # The browser directory is grouped by the administrator's model tag. The
    # public group id is presentation-only; the exact model id still selects
    # the authorized route and is normalized back to the managed provider
    # before it reaches DSH.
    if provider_id == _public_dsh_group_name(model_id, model).casefold():
        return True
    if provider_id == expected:
        return True
    return {provider_id, expected} == {"deepseek", "deepseek-official"}


def _find_authorized_dsh_model(
    provider: object,
    wire_model_id: object,
    authorized: dict[str, dict],
) -> tuple[str, dict] | None:
    for model_id, model in authorized.items():
        if _dsh_model_matches(provider, wire_model_id, model_id, model):
            return model_id, model
    return None


def _project_model_page_display(
    model_id: str,
    model: dict,
    source: dict,
    model_groups: list[dict] | None = None,
) -> dict:
    """Overlay model-page presentation while leaving DSH capabilities intact."""

    projected = dict(source)
    projected["id"] = model_id
    display_name = str(model.get("name") or model_id).strip() or model_id
    projected["name"] = display_name
    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") or model.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    presentation_model = {
        **model,
        "info": {
            **info,
            "meta": with_default_model_group(
                meta,
                model_id=_dsh_catalog_model_id(model_id, model),
                provider=str(
                    _model_value(model, "catalogProvider")
                    or _model_value(model, "provider_family")
                    or meta.get("catalogProvider")
                    or ""
                ),
                groups=model_groups or (),
                api_type=str(_model_value(model, "api_type") or ""),
            ),
        },
    }
    description = _display_model_description(
        display_name, _model_value(model, "description")
    )
    if description is not None:
        projected["description"] = description
    else:
        projected.pop("description", None)
    tags = _model_tags(presentation_model)
    if tags:
        projected["tags"] = tags
    else:
        projected.pop("tags", None)
    projected["groupLabel"] = model_group_name(presentation_model)
    projected["isImageModel"] = is_image_model(model)
    if is_image_model(model):
        from open_webui.utils.image_generation import image_generation_catalog

        projected["imageGeneration"] = image_generation_catalog(model)
        projected.pop("reasoning", None)
        projected.pop("preferredReasoningEffort", None)
    else:
        projected.pop("imageGeneration", None)
    projected.pop("iconUrl", None)
    declared_input = _declared_input_modalities(model)
    if declared_input is not None:
        projected["inputModalities"] = declared_input
    projected["outputModalities"] = _model_output_modalities(model)
    projected["price"] = published_price(_dsh_catalog_model_id(model_id, model))
    projected["webToolDefaults"] = session_web_tool_defaults()
    return projected


def _project_model_groups(
    groups: object,
    authorized: dict[str, dict],
    preferences: dict[str, str] | None = None,
    model_groups: list[dict] | None = None,
    model_order: list[str] | None = None,
) -> list[dict]:
    """Apply admin visibility and regroup models by their administrator tag.

    DSH's native catalog commonly emits one provider group per configured
    WangH route.  That is an implementation detail, not a useful selector
    hierarchy.  The OpenWebUI tag is the product grouping (Claude, Openai,
    China, ...), so collect all authorized models under one stable public group
    while retaining the exact model ids and DSH capabilities.
    """

    # A native pi-ai catalog can still contain the upstream provider group
    # alongside the WangH-managed route we synchronized for the same model.
    # Both entries may have the same model id, but their capability metadata
    # is not interchangeable (for example DeepSeek's native entry may expose
    # ``low`` while the managed route supports only ``off/high/max``).  Pick
    # the managed route before projecting anything so a stale native group can
    # never hide the exact route selected by OpenWebUI.
    candidates: dict[str, tuple[int, int, int, dict, dict, dict]] = {}
    if not isinstance(groups, list):
        groups = []

    def route_priority(provider: object, model_id: str, model: dict) -> int:
        provider_id = str(provider or "").strip().casefold()
        managed = managed_dsh_provider_name(model_id).casefold()
        public = _public_dsh_group_name(model_id, model).casefold()
        if provider_id == managed:
            return 0
        if provider_id == public:
            return 1
        # Keep any other WangH route ahead of a provider's built-in catalog.
        if provider_id.startswith("wanglab-model-"):
            return 2
        return 3

    for group_index, raw_group in enumerate(groups):
        if not isinstance(raw_group, dict) or not isinstance(
            raw_group.get("models"), list
        ):
            continue
        for model_index, raw_model in enumerate(raw_group["models"]):
            if not isinstance(raw_model, dict):
                continue
            match = _find_authorized_dsh_model(
                raw_group.get("id"), raw_model.get("id"), authorized
            )
            if match is None:
                continue
            model_id, model = match
            if not _dsh_model_matches(
                raw_group.get("id"), raw_model.get("id"), model_id, model
            ):
                continue
            candidate = (
                route_priority(raw_group.get("id"), model_id, model),
                group_index,
                model_index,
                raw_group,
                raw_model,
                model,
            )
            previous = candidates.get(model_id)
            if previous is None or candidate[:3] < previous[:3]:
                candidates[model_id] = candidate

    group_labels = {
        group["name"].casefold(): group["name"] for group in model_groups or []
    }
    presentation_order = {
        model["id"]: index
        for index, model in enumerate(
            sort_model_directory(
                list(authorized.values()), model_groups or [], model_order or []
            )
        )
    }
    grouped: dict[str, dict] = {}
    for (
        _priority,
        _group_index,
        _model_index,
        raw_group,
        raw_model,
        model,
    ) in sorted(
        candidates.values(), key=lambda item: presentation_order[item[5]["id"]]
    ):
        model_id = str(model.get("id") or "").strip()
        if not model_id:
            continue
        projected = _project_model_page_display(
            model_id, model, raw_model, model_groups=model_groups
        )
        projected["groupLabel"] = group_labels.get(
            projected["groupLabel"].casefold(), projected["groupLabel"]
        )
        preferred = (preferences or {}).get(model_id)
        raw_reasoning = raw_model.get("reasoning")
        raw_efforts = (
            raw_reasoning.get("efforts") if isinstance(raw_reasoning, dict) else None
        )
        valid_efforts = (
            {
                str(item.get("id"))
                for item in raw_efforts
                if isinstance(item, dict) and str(item.get("id") or "").strip()
            }
            if isinstance(raw_efforts, list)
            else set()
        )
        if preferred and preferred in valid_efforts and not is_image_model(model):
            projected["preferredReasoningEffort"] = preferred
        else:
            projected.pop("preferredReasoningEffort", None)
        group_id = _public_dsh_group_name(model_id, model)
        group = grouped.get(group_id)
        if group is None:
            label = projected["groupLabel"]
            group = {
                "id": group_id,
                "name": label,
                "label": label,
                "iconUrl": model_group_icon_url(label),
                "models": [],
            }
            grouped[group_id] = group
        existing_ids = {str(item.get("id")) for item in group["models"]}
        if model_id not in existing_ids:
            group["models"].append(projected)
    return [group for group in grouped.values() if group["models"]]


def _project_native_model_selection(selection: dict, request, user, context=None, authorized=None) -> None:
    """Map a durable route to the same authorized model identity used by the menu."""
    if authorized is None:
        authorized = _authorized_model_catalog(request, user, include_images=True)
    match = _find_authorized_dsh_model(selection.get("provider"), selection.get("model"), authorized)
    if match is None:
        return
    model_id, model = match
    selection["provider"] = _public_dsh_group_name(model_id, model)
    selection["model"] = model_id
    if is_image_model(model):
        selection.pop("reasoningEffort", None)
        from open_webui.utils.image_generation import normalize_image_options

        selection["imageGeneration"] = normalize_image_options(
            selection.get("imageGeneration") or _session_image_options(context, model_id, user, model),
            model=model,
        )
    else:
        selection.pop("imageGeneration", None)


def _may_carry_model_selection(raw: str | bytes) -> bool:
    """Cheap pre-check: can this raw wire frame contain a model selection?"""
    if isinstance(raw, (bytes, bytearray)):
        return b"modelSelection" in raw or b"model/selection" in raw
    return "modelSelection" in raw or "model/selection" in raw


def _project_native_model_wire(value, request, user, context) -> None:
    """Project snapshots and incremental selections, sharing one authorized lookup."""
    authorized = None

    def selection(item):
        nonlocal authorized
        if not isinstance(item, dict):
            return
        if authorized is None:
            authorized = _authorized_model_catalog(request, user, include_images=True)
        _project_native_model_selection(item, request, user, context, authorized)

    def projection(item):
        if isinstance(item, dict):
            for name in ("next", "lastUsed", "pending"):
                selection(item.get(name))

    def walk(item):
        if isinstance(item, dict):
            if item.get("type") == "projection" and item.get("key") == "modelSelection":
                projection(item.get("value"))
            if item.get("type") == "projection" and isinstance(item.get("changes"), list):
                for change in item["changes"]:
                    if isinstance(change, dict) and change.get("key") == "modelSelection":
                        projection(change.get("val"))
            if item.get("type") == "model/selection":
                selection(item.get("data"))
            for key, child in item.items():
                if key == "modelSelection":
                    projection(child)
                elif isinstance(child, (dict, list)):
                    walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)


def _project_llm_models_response(
    body: bytes,
    request: Request,
    user,
    context: Optional[DshChatContext] = None,
) -> bytes:
    """Project WangH visibility/display onto DSH's host-owned catalog."""

    try:
        envelope = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body
    if not isinstance(envelope, dict):
        return body
    result = envelope.get("result")
    value = result.get("value") if isinstance(result, dict) else None
    if (
        not isinstance(result, dict)
        or result.get("ok") is not True
        or not isinstance(value, dict)
    ):
        return body
    authorized = _authorized_model_catalog(request, user, include_images=True)

    value["groups"] = _project_model_groups(
        value.get("groups"), authorized, _reasoning_effort_preferences(user),
        getattr(request.app.state.config, "MODEL_GROUPS", None),
        getattr(request.app.state.config, "MODEL_ORDER_LIST", None),
    )
    value["routableProviders"] = [group["id"] for group in value["groups"]]
    if context is not None:
        identity = _embedded_model_metadata(request, user, context).get("identity")
        if isinstance(identity, dict):
            value["default"] = {key: identity[key] for key in ("provider", "model", "reasoningEffort", "imageGeneration") if key in identity}
    if isinstance(value.get("default"), dict):
        _project_native_model_selection(value["default"], request, user, context, authorized)
    visible_providers = {
        value
        for model_id, model in authorized.items()
        for value in (
            managed_dsh_provider_name(model_id),
            _public_dsh_group_name(model_id, model),
        )
    }
    failures = value.get("failures")
    value["failures"] = (
        [
            failure
            for failure in failures
            if isinstance(failure, dict)
            and str(failure.get("id") or "").strip().lower() in visible_providers
        ]
        if isinstance(failures, list)
        else []
    )

    result = dict(result)
    result["value"] = value
    envelope = dict(envelope)
    envelope["result"] = result
    return json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _project_session_model_state_response(
    body: bytes,
    request: Request,
    user,
    context: Optional[DshChatContext] = None,
) -> bytes:
    """Project the complete authorized DSH session model directory."""

    try:
        envelope = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body
    result = envelope.get("result") if isinstance(envelope, dict) else None
    value = result.get("value") if isinstance(result, dict) else None
    if not isinstance(value, dict) or result.get("ok") is not True:
        return body

    authorized = _authorized_model_catalog(request, user, include_images=True)
    value["groups"] = _project_model_groups(
        value.get("groups"), authorized, _reasoning_effort_preferences(user),
        getattr(request.app.state.config, "MODEL_GROUPS", None),
        getattr(request.app.state.config, "MODEL_ORDER_LIST", None),
    )
    visible_providers = {
        provider
        for model_id, model in authorized.items()
        for provider in (
            managed_dsh_provider_name(model_id),
            _public_dsh_group_name(model_id, model),
        )
    }
    failures = value.get("failures")
    value["failures"] = (
        [
            failure
            for failure in failures
            if isinstance(failure, dict)
            and str(failure.get("id") or "").strip().lower() in visible_providers
        ]
        if isinstance(failures, list)
        else []
    )
    current = value.get("current")
    if isinstance(current, dict):
        match = _find_authorized_dsh_model(
            current.get("provider"), current.get("model"), authorized
        )
        if match is not None:
            model_id, model = match
            current = dict(current)
            current["provider"] = _public_dsh_group_name(model_id, model)
            current["model"] = model_id
            # Do not carry an effort from a duplicate/native route.  The
            # selected managed model is the sole capability source; an
            # unsupported value must disappear so the client lets DSH choose
            # its native default instead of submitting it again.
            projected_model = next(
                (
                    item
                    for group in value["groups"]
                    if group.get("id") == current["provider"]
                    for item in group.get("models", [])
                    if item.get("id") == model_id
                ),
                None,
            )
            effort = (
                projected_model.get("preferredReasoningEffort")
                if isinstance(projected_model, dict)
                else None
            ) or current.get("reasoningEffort")
            reasoning = (
                projected_model.get("reasoning")
                if isinstance(projected_model, dict)
                else None
            )
            efforts = reasoning.get("efforts") if isinstance(reasoning, dict) else None
            supported = (
                {
                    str(item.get("id"))
                    for item in efforts
                    if isinstance(item, dict) and str(item.get("id") or "").strip()
                }
                if isinstance(efforts, list)
                else set()
            )
            if not isinstance(effort, str) or effort not in supported:
                current.pop("reasoningEffort", None)
            else:
                current["reasoningEffort"] = effort
            if is_image_model(model):
                current.pop("reasoningEffort", None)
                current["imageGeneration"] = _session_image_options(context, model_id, user, model)
            else:
                current.pop("imageGeneration", None)
            value["current"] = current
            # The managed route was synchronized before this RPC. A removed
            # run-scoped route may be the durable native selection, but its
            # public equivalent remains routable and is what the UI submits.
            value["routable"] = True
        else:
            value["routable"] = False
    return json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _normalize_session_model_selection(
    envelope: dict,
    request: Request,
    user,
    context: Optional[DshChatContext] = None,
) -> tuple[dict, tuple[str, dict] | None]:
    """Translate a public model alias while leaving DSH-owned effort opaque."""

    payload = envelope["payload"]
    authorized = _authorized_model_catalog(request, user)
    provider = payload.get("provider")
    model_value = str(payload.get("model") or "").strip()
    model = authorized.get(model_value)
    match = (model_value, model) if model is not None else None
    if match is None:
        match = _find_authorized_dsh_model(provider, model_value, authorized)
    if match is None:
        return envelope, None
    model_id, model = match
    normalized_payload = dict(payload)
    normalized_payload["provider"] = managed_dsh_provider_name(model_id)
    normalized_payload["model"] = model_id
    if is_image_model(model):
        from open_webui.utils.image_generation import normalize_image_options

        normalized_payload["imageGeneration"] = normalize_image_options(
            payload.get("imageGeneration", _default_image_options(user)), model=model
        )
        normalized_payload.pop("reasoningEffort", None)
    else:
        normalized_payload.pop("imageGeneration", None)
    return {**envelope, "payload": normalized_payload}, match


def _persist_dsh_selection_response(
    body: bytes,
    request: Request,
    user,
    context: DshChatContext,
    requested_effort: object = None,
    requested_image_options: object = None,
) -> tuple[bytes, Optional[Response]]:
    """Persist only a selection DSH accepted, then project its alias back."""

    try:
        envelope = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body, None
    if not isinstance(envelope, dict):
        return body, None
    result = envelope.get("result")
    selected = (
        result.get("value", {}).get("selected") if isinstance(result, dict) else None
    )
    if (
        not isinstance(result, dict)
        or result.get("ok") is not True
        or not isinstance(selected, dict)
    ):
        return body, None
    authorized = _authorized_model_catalog(request, user)
    match = _find_authorized_dsh_model(
        selected.get("provider"), selected.get("model"), authorized
    )
    if match is None:
        return body, _rpc_error(
            envelope.get("rpcId"),
            code="model-unavailable",
            message="the selected DSH model is not available in WanglabAI model management",
            details={
                "provider": selected.get("provider"),
                "model": selected.get("model"),
            },
        )
    model_id, model = match
    protocol = protocol_for_model(model)
    from open_webui.utils.image_generation import normalize_image_options

    image_options = normalize_image_options(requested_image_options or _default_image_options(user), model=model) if is_image_model(model) else None
    session_id = str(_session_value(context.session, "id") or "")
    if session_id:
        try:
            persisted = Agents.set_session_model(
                session_id,
                user_id=str(user.id),
                model_id=model_id,
                protocol=protocol,
                **({"image_options": image_options} if image_options is not None else {}),
            )
        except Exception:
            log.exception(
                "Could not persist DSH model selection for chat %s", context.chat_id
            )
            return body, _rpc_error(
                envelope.get("rpcId"),
                code="internal",
                message="WanglabAI could not persist the selected model",
                details={"sessionId": context.harness_session_id},
            )
    else:
        persisted = _update_ephemeral_draft(
            str(user.id), context.chat_id, model_id=model_id, protocol=protocol,
            initialized_model_id=model_id,
            image_options=image_options,
        )
    if not persisted:
        return body, _rpc_error(
            envelope.get("rpcId"),
            code="session-not-found",
            message="the WanglabAI session is no longer available",
            details={"sessionId": context.harness_session_id},
        )
    # A model switch is an explicit user choice even when the browser omitted
    # the effort. In that case DSH materializes the exact adapter default in
    # `selected`; remember that resolved value so this user sees the same
    # effort the next time they select this exact model.
    resolved_effort = str(
        requested_effort or selected.get("reasoningEffort") or ""
    ).strip() if image_options is None else ""
    if resolved_effort:
        _remember_reasoning_effort(user, model_id, resolved_effort)
    if image_options is not None:
        _remember_image_resolution(user, image_options["resolution"])
    projected = dict(selected)
    projected["provider"] = _public_dsh_group_name(model_id, model)
    projected["model"] = model_id
    if image_options is not None:
        projected["imageGeneration"] = image_options
    else:
        projected.pop("imageGeneration", None)
    if resolved_effort:
        projected["reasoningEffort"] = resolved_effort
    else:
        projected.pop("reasoningEffort", None)
    result = dict(result)
    value = dict(result.get("value") or {})
    value["selected"] = projected
    result["value"] = value
    envelope["result"] = result
    return (
        json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode("utf-8"),
        None,
    )


def _settings_dict(user) -> dict:
    settings = getattr(user, "settings", None)
    if hasattr(settings, "model_dump"):
        settings = settings.model_dump()
    return dict(settings) if isinstance(settings, dict) else {}


def _agent_mode_document(user) -> dict:
    wangh = _settings_dict(user).get("wangh")
    raw = wangh.get("agent_modes") if isinstance(wangh, dict) else None
    document = dict(raw) if isinstance(raw, dict) else {}
    items = document.get("items")
    document["items"] = dict(items) if isinstance(items, dict) else {}
    document["default"] = str(document.get("default") or "minimal").strip().lower()
    permission = document.get("default_permission")
    document["default_permission"] = (
        permission if permission in {"read-only", "workspace-write", "danger-full-access"}
        else "workspace-write"
    ) if isinstance(permission, str) else "workspace-write"
    return document


def _default_terminal_permission(user) -> str:
    return _agent_mode_document(user)["default_permission"]


# Chat's single Search switch controls web_search and web_fetch together. It is
# saved under "fetch", the key the native session already persists.
_OPTIONAL_MODE_CAPABILITIES = {
    "minimal": ("fetch", "image", "professional_search"),
    "standard": ("image", "professional_search", "subagents", "workflow", "goal"),
}


def _mode_capability_defaults(document: dict) -> dict[str, dict[str, bool]]:
    """Project account choices over the optional capabilities' initial defaults."""
    raw = document.get("capability_defaults")
    raw = raw if isinstance(raw, dict) else {}
    return {
        mode: {
            name: (raw[mode].get(name, name == "fetch") is True
                   if isinstance(raw.get(mode), dict) else name == "fetch")
            for name in names
        }
        for mode, names in _OPTIONAL_MODE_CAPABILITIES.items()
    }


def _mode_from_document(document: dict, value: object) -> tuple[str, dict]:
    mode_id = str(value or "").strip().lower()
    if mode_id in DSH_WIRE_AGENT_PRESETS:
        return mode_id, {"base": mode_id}
    item = document["items"].get(mode_id)
    if not isinstance(item, dict):
        raise ValueError(f'Unknown WangH mode: "{mode_id}"')
    base = normalize_dsh_agent_preset(item.get("base"))
    return mode_id, {**item, "base": base}


def _agent_mode(user, value: object) -> tuple[str, dict]:
    return _mode_from_document(_agent_mode_document(user), value)


def _default_agent_mode(user) -> tuple[str, dict]:
    document = _agent_mode_document(user)
    return _mode_from_document(document, document["default"])


def _wire_dsh_agent_preset(value: object, user=None) -> str:
    """Resolve one public WangH mode to its native DSH composition."""

    return (
        normalize_dsh_agent_preset(value)
        if user is None
        else _agent_mode(user, value)[1]["base"]
    )


def _public_dsh_agent_preset(
    value: object, context: Optional[DshChatContext] = None
) -> str:
    """Project a native composition as the current WangH mode."""

    wire = normalize_dsh_agent_preset(value)
    if context is None:
        return wire
    state = _session_value(context.session, "context_state", {})
    if not isinstance(state, dict) or state.get("agent_preset") != wire:
        return wire
    mode = str(state.get("agent_mode") or "").strip().lower()
    return mode or wire


def _preset_rpc_error(rpc_id: object, value: object, user=None) -> Response:
    """Build a stable error for hidden/invalid preset RPCs."""

    available = list(DSH_PUBLIC_AGENT_PRESETS)
    if user is not None:
        available.extend(_agent_mode_document(user)["items"])

    return _rpc_error(
        rpc_id,
        code="agent-preset-not-found",
        message="the requested WangH agent mode is unavailable",
        details={
            "agentPreset": str(value or ""),
            "available": available,
        },
    )


def _rewrite_agent_preset_roster(body: bytes, user) -> Optional[bytes]:
    """Project built-in and per-user WangH modes onto DSH's roster."""

    try:
        envelope = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(envelope, dict):
        return None
    result = envelope.get("result")
    value = result.get("value") if isinstance(result, dict) else None
    presets = value.get("presets") if isinstance(value, dict) else None
    if (
        not isinstance(result, dict)
        or result.get("ok") is not True
        or not isinstance(presets, list)
    ):
        return None

    visible: list[dict] = []
    seen: set[str] = set()
    for item in presets:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or "").strip().lower()
        if raw_id not in DSH_WIRE_AGENT_PRESETS:
            continue
        public_id = _public_dsh_agent_preset(raw_id)
        if public_id in seen:
            continue
        seen.add(public_id)
        projected = dict(item)
        projected["id"] = public_id
        visible.append(projected)

    document = _agent_mode_document(user)
    default = document["default"]
    for item in visible:
        item["isDefault"] = item["id"] == default
    for mode_id, mode in document["items"].items():
        if not isinstance(mode, dict):
            continue
        base = str(mode.get("base") or "").strip().lower()
        if not _AGENT_MODE_ID.fullmatch(mode_id) or base not in DSH_WIRE_AGENT_PRESETS:
            continue
        name = str(mode.get("name") or mode_id).strip() or mode_id
        visible.append(
            {
                "id": mode_id,
                "trust": "user",
                "isDefault": mode_id == default,
                "name": name,
                "description": str(
                    mode.get("description")
                    or f"基于 {'Chat' if base == 'minimal' else 'Work'} 的自定义模式；可在首条消息前通过拓展调整能力。"
                ),
            }
        )

    value = dict(value)
    order = {preset: index for index, preset in enumerate(DSH_PUBLIC_AGENT_PRESETS)}
    visible.sort(key=lambda item: (order.get(item["id"], len(order)), item["id"]))
    value["presets"] = visible
    value["authorable"] = True
    value["hasDocument"] = False
    value["default"] = default
    result = dict(result)
    result["value"] = value
    envelope = dict(envelope)
    envelope["result"] = result
    return json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _update_agent_modes(user, mutate) -> dict:
    updated = Users.update_wangh_agent_modes_by_id(str(user.id), mutate)
    if updated is None:
        raise ValueError("WangH user not found")
    settings = _settings_dict(user)
    wangh = settings.get("wangh")
    wangh = dict(wangh) if isinstance(wangh, dict) else {}
    wangh["agent_modes"] = updated
    settings["wangh"] = wangh
    user.settings = settings
    return updated


def _set_default_agent_mode(user, requested: object) -> str:
    mode_id, _ = _agent_mode(user, requested)

    def make_default(document: dict) -> dict:
        _mode_from_document({**document, "items": dict(document.get("items") or {})}, mode_id)
        return {**document, "default": mode_id, "items": dict(document.get("items") or {})}

    _update_agent_modes(user, make_default)
    return mode_id


def _set_default_terminal_permission(user, preset: str) -> str:
    if preset not in {"read-only", "workspace-write", "danger-full-access"}:
        raise ValueError("Invalid permission preset")
    _update_agent_modes(user, lambda document: {**document, "default_permission": preset})
    return preset


def _set_default_mode_capability(user, mode: str, capability: str, enabled: bool) -> dict:
    if capability not in _OPTIONAL_MODE_CAPABILITIES.get(mode, ()):
        raise ValueError("This mode capability is not configurable")

    def save(document: dict) -> dict:
        saved = document.get("capability_defaults")
        saved = dict(saved) if isinstance(saved, dict) else {}
        # Preserve which defaults the user actually chose. An unrelated image
        # preference must not replace the model's Fetch default.
        previous = saved.get(mode)
        saved[mode] = {
            **(previous if isinstance(previous, dict) else {}), capability: enabled,
        }
        return {**document, "capability_defaults": saved}

    return _mode_capability_defaults(_update_agent_modes(user, save))


def _agent_mode_error(rpc_id: object, mode_id: object, reason: str) -> Response:
    return _rpc_error(
        rpc_id,
        code="agent-preset-invalid",
        message=reason,
        details={"agentPreset": str(mode_id or ""), "reason": reason},
    )


def _local_agent_mode_rpc(user, envelope: dict) -> Optional[Response]:
    """Serve per-user mode management without mutating the shared DSH host."""

    method = envelope.get("method")
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return None
    rpc_id = envelope.get("rpcId")

    if method == "agentPreset.copy":
        mode_id = str(payload.get("agentPreset") or "").strip().lower()
        source_id = str(payload.get("from") or "").strip().lower()
        name = str(payload.get("name") or mode_id).strip()
        if not _AGENT_MODE_ID.fullmatch(mode_id):
            return _agent_mode_error(
                rpc_id,
                mode_id,
                "Mode ID must use lowercase letters, numbers, and hyphens",
            )
        if mode_id in DSH_WIRE_AGENT_PRESETS:
            return _agent_mode_error(
                rpc_id, mode_id, "Built-in mode IDs cannot be replaced"
            )
        if not name or len(name) > 80:
            return _agent_mode_error(
                rpc_id, mode_id, "Mode name must contain 1 to 80 characters"
            )

        try:

            def create(document: dict) -> dict:
                current = {
                    **document,
                    "default": str(document.get("default") or "minimal")
                    .strip()
                    .lower(),
                    "items": dict(document.get("items") or {}),
                }
                if mode_id in current["items"]:
                    raise ValueError("A mode with this ID already exists")
                if len(current["items"]) >= _AGENT_MODE_LIMIT:
                    raise ValueError(
                        f"A user may save at most {_AGENT_MODE_LIMIT} custom modes"
                    )
                _, source = _mode_from_document(current, source_id)
                created = {"name": name, "base": source["base"]}
                for key in ("skills", "tools"):
                    if isinstance(source.get(key), list):
                        created[key] = list(source[key])
                current["items"][mode_id] = created
                return current

            _update_agent_modes(user, create)
        except ValueError as error:
            return _agent_mode_error(rpc_id, mode_id, str(error))
        return _rpc_ok(rpc_id, {"agentPreset": mode_id})

    if method == "agentPreset.remove":
        mode_id = str(payload.get("agentPreset") or "").strip().lower()
        if mode_id in DSH_WIRE_AGENT_PRESETS:
            return _agent_mode_error(
                rpc_id, mode_id, "Built-in modes cannot be deleted"
            )
        try:

            def remove(document: dict) -> dict:
                items = dict(document.get("items") or {})
                if mode_id not in items:
                    raise ValueError("Mode not found")
                items.pop(mode_id)
                default = str(document.get("default") or "minimal").strip().lower()
                return {
                    **document,
                    "default": "minimal" if default == mode_id else default,
                    "items": items,
                }

            _update_agent_modes(user, remove)
        except ValueError as error:
            return _agent_mode_error(rpc_id, mode_id, str(error))
        return _rpc_ok(rpc_id, {})

    if method == "agentPreset.read":
        mode_id = str(payload.get("agentPreset") or "").strip().lower()
        if mode_id in DSH_WIRE_AGENT_PRESETS:
            return None
        try:
            _, mode = _agent_mode(user, mode_id)
        except ValueError:
            return _preset_rpc_error(rpc_id, mode_id, user)
        return _rpc_ok(
            rpc_id,
            {
                "agentPreset": mode_id,
                "trust": "user",
                "name": str(mode.get("name") or mode_id),
                "description": str(mode.get("description") or ""),
                "content": json.dumps(
                    {
                        "base": mode["base"],
                        "skills": mode.get("skills"),
                        "tools": mode.get("tools"),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            },
        )

    if method == "agentPreset.openDocument":
        return _agent_mode_error(
            rpc_id,
            payload.get("agentPreset"),
            "Custom modes are configured with Extensions before the first message",
        )

    if method == "settings.update" and payload.get("ns") == "agent-presets":
        patch = payload.get("patch")
        requested = patch.get("default") if isinstance(patch, dict) else None
        try:
            mode_id = _set_default_agent_mode(user, requested)
        except ValueError:
            return _preset_rpc_error(rpc_id, requested, user)
        return _rpc_ok(
            rpc_id,
            {
                "ns": "agent-presets",
                "schema": {},
                "value": {"default": mode_id},
                "user": {"default": mode_id},
                "applies": "live",
                "secrets": [],
                "revision": int(time.time() * 1000),
            },
        )

    return None


def _session_agent_mode(context: DshChatContext) -> str:
    state = _session_value(context.session, "context_state", {})
    if not isinstance(state, dict):
        return ""
    return (
        str(state.get("agent_mode") or state.get("agent_preset") or "").strip().lower()
    )


def _workspace_initialization(user, context: DshChatContext) -> dict | None:
    draft = _draft_contexts.get((str(user.id), context.chat_id))
    state = draft if isinstance(draft, dict) else _session_value(context.session, "context_state", {})
    pending = state.get("workspace_initialization") if isinstance(state, dict) else None
    return pending if isinstance(pending, dict) and pending.get("session_id") == context.harness_session_id else None


def _save_workspace_initialization(user, context: DshChatContext, pending: dict | None) -> None:
    draft = _draft_contexts.get((str(user.id), context.chat_id))
    if isinstance(draft, dict):
        if pending is None:
            draft.pop("workspace_initialization", None)
        else:
            draft["workspace_initialization"] = pending
        return
    state = dict(_session_value(context.session, "context_state", {}))
    if pending is None:
        state.pop("workspace_initialization", None)
    else:
        state["workspace_initialization"] = pending
    saved = Agents.update_context(
        _session_value(context.session, "id"), state=state,
        source_seq=_session_value(context.session, "context_source_seq", 0),
        expected_version=_session_value(context.session, "context_version", 0),
    )
    if saved is None:
        raise HTTPException(status_code=409, detail="Conversation settings changed while selecting a workspace")


async def _restore_workspace_initialization(target, user, context, pending) -> None:
    """Restore the old blank session's explicit choices into its replacement."""
    values = pending["values"]
    selection = values.get("modelSelection", {}).get("next")
    if isinstance(selection, dict):
        await _target_rpc(target, "session.selectModel", {"sessionId": context.harness_session_id, **selection},
            rpc_id=f"workspace-model:{uuid.uuid4().hex}")
        _update_ephemeral_draft(str(user.id), context.chat_id,
            initialized_model_id=_session_value(context.session, "model_id"))
    for key, domain in (("enabledSkills", "skills"), ("enabledTools", "tools")):
        chosen = values.get(key)
        if isinstance(chosen, dict):
            payload = {"sessionId": context.harness_session_id, domain: chosen[domain]}
            if domain == "tools":
                for name in ("subagentsEnabled", "webToolOverrides"):
                    if name in chosen:
                        payload[name] = chosen[name]
            await _target_rpc(target, f"{domain[:-1]}.select", payload,
                rpc_id=f"workspace-{domain}:{uuid.uuid4().hex}")
    plan = values.get("plan")
    if isinstance(plan, dict) and (plan.get("active") or plan.get("pending")):
        active = bool(plan.get("active")) != bool(plan.get("pending"))
        await _target_rpc(target, "commands/execute", {"args": {
            "agentId": context.harness_session_id, "line": "/plan" if active else "/plan off", "images": [],
        }}, rpc_id=f"workspace-plan:{uuid.uuid4().hex}")
    _save_workspace_initialization(user, context, None)


def _save_agent_mode_selection(
    user, context: DshChatContext, domain: str, selected: list[str]
) -> None:
    mode_id = _session_agent_mode(context)
    if mode_id in DSH_WIRE_AGENT_PRESETS or domain not in {"skills", "tools"}:
        return

    def save(document: dict) -> dict:
        items = dict(document.get("items") or {})
        mode = items.get(mode_id)
        if not isinstance(mode, dict):
            return {**document, "default": document.get("default", "minimal"), "items": items}
        items[mode_id] = {**mode, domain: list(dict.fromkeys(selected))}
        return {**document, "default": document.get("default", "minimal"), "items": items}

    _update_agent_modes(user, save)


async def _apply_agent_mode_capabilities(
    target: DshProxyTarget,
    user,
    session_id: str,
    mode_id: str,
    writing: bool = False,
) -> None:
    _, mode = _agent_mode(user, mode_id)

    async def select(domain: str, selected: list[str]) -> None:
        singular = domain[:-1]
        await _target_rpc(
            target,
            f"{singular}.select",
            {"sessionId": session_id, domain: selected},
            rpc_id=f"wangh-mode:{mode_id}:{domain}:select:{uuid.uuid4().hex}",
        )

    # Untouched defaults keep native initialization free of extra catalog RPCs.
    # A saved market choice overlays only optional tools; the native host owns
    # required tools and records explicit delegation consent in the session.
    if mode_id in DSH_WIRE_AGENT_PRESETS:
        document = _agent_mode_document(user)
        saved = document.get("capability_defaults")
        saved_mode = saved.get(mode_id) if isinstance(saved, dict) else None
        if not isinstance(saved_mode, dict) and not writing:
            return
        defaults = _mode_capability_defaults(document)[mode_id]
        if writing:
            # The writing copilot starts with professional search on.
            defaults["professional_search"] = True
        explicit_fetch = saved_mode.get("fetch") if isinstance(saved_mode, dict) else None
        if not isinstance(explicit_fetch, bool):
            defaults.pop("fetch", None)
        catalog = await _target_rpc(
            target, "tool.list", {"sessionId": session_id},
            rpc_id=f"wangh-mode:{mode_id}:tools:list:{uuid.uuid4().hex}",
        )
        selected = []
        delegation_enabled = False
        for tool in catalog["tools"]:
            capability = {
                "web_fetch": "fetch", "web_search": "fetch",
                "generate_image": "image", "create_goal": "goal", "web_research": "professional_search",
            }.get(tool["name"]) or tool.get("group")
            if tool.get("required") or defaults.get(capability, tool.get("enabled", False)):
                selected.append(tool["name"])
                delegation_enabled = delegation_enabled or capability in {"subagents", "workflow"}
        payload = {"sessionId": session_id, "tools": selected, "subagentsEnabled": delegation_enabled}
        if isinstance(explicit_fetch, bool):
            payload["webToolOverrides"] = {"fetch": explicit_fetch}
        await _target_rpc(
            target, "tool.select",
            payload,
            rpc_id=f"wangh-mode:{mode_id}:tools:select:{uuid.uuid4().hex}",
        )
        return

    for domain in ("skills", "tools"):
        selected = mode.get(domain)
        if isinstance(selected, list):
            await select(domain, selected)


async def _is_writing_chat(user, chat_id: str) -> bool:
    return "project_id" in (await asyncio.to_thread(_library_link, user, chat_id) or {})


async def _new_draft_mode_defaults(
    target: DshProxyTarget, user, context: DshChatContext
) -> str | None:
    """Initialize absent owned drafts, retaining their mode across failed attempts."""
    if _workspace_initialization(user, context) is not None:
        return None
    draft = _draft_contexts.get((str(user.id), context.chat_id))
    if (
        not isinstance(draft, dict)
        or _session_value(context.session, "id") is not None
        or draft.get("harness_session_id") != context.harness_session_id
        or draft.get("native_harness_session_id") == context.harness_session_id
    ):
        return None
    pending = draft.get("pending_mode_defaults")
    if isinstance(pending, dict) and pending.get("session_id") == context.harness_session_id:
        return pending["mode_id"]
    mode_id = _session_agent_mode(context) or _default_agent_mode(user)[0]
    _, mode = _agent_mode(user, mode_id)
    if mode_id in DSH_WIRE_AGENT_PRESETS:
        defaults = _agent_mode_document(user).get("capability_defaults")
        if (not isinstance(defaults, dict) or not isinstance(defaults.get(mode_id), dict)) \
                and not await _is_writing_chat(user, context.chat_id):
            return None
    elif not any(isinstance(mode.get(domain), list) for domain in ("skills", "tools")):
        return None
    # Only account capability defaults require the pre-existing discovery RPC.
    # Plain drafts recover durable choices only if native creation conflicts.
    catalog = await _target_rpc(
        target, "session.list", {"sessionIds": [context.harness_session_id]},
        rpc_id=f"wangh-draft-existing:{context.chat_id}:{uuid.uuid4().hex}",
    )
    existing = next(
        (item for item in catalog["items"]
         if item.get("sessionId") == context.harness_session_id), None,
    )
    if existing is not None:
        await _recover_draft_create_mode(target, user, context)
        return None
    # The scoped create route serializes this draft.  Keep the new-identity
    # fact until initialization succeeds, including when native create lands
    # but model/capability selection fails.  It deliberately does not survive
    # a process restart, where an existing native session must be preserved.
    draft["pending_mode_defaults"] = {
        "session_id": context.harness_session_id, "mode_id": mode_id,
    }
    return mode_id


async def _recover_draft_create_mode(target: DshProxyTarget, user, context: DshChatContext, *, preset_state=None) -> None:
    """Read authoritative native choices only when an existing draft needs recovery."""
    if preset_state is None:
        projection = await _target_rpc(
            target, "session.projections", {"sessionId": context.harness_session_id},
            rpc_id=f"wangh-draft-projections:{context.chat_id}:{uuid.uuid4().hex}",
        )
    async def session_rpc(method, payload, *, rpc_id):
        return await _target_rpc(target, method, payload, rpc_id=rpc_id)

    try:
        actual, recorded = preset_state if preset_state is not None else await dsh_session_preset(
            session_rpc, projection, rpc_id=f"wangh-draft-mode:{context.chat_id}:{uuid.uuid4().hex}")
        preset = normalize_dsh_agent_preset(actual)
    except (ValueError, DshSessionIdentityError) as error:
        raise HTTPException(status_code=409, detail="WanglabAI conversation mode is unavailable") from error
    if not recorded:
        # Reading the effective default does not commit a Session mode.
        _draft_contexts[(str(user.id), context.chat_id)].pop("pending_mode_defaults", None)
        return
    mode_id = _session_agent_mode(context)
    try:
        if _wire_dsh_agent_preset(mode_id, user) != preset:
            mode_id = preset
    except ValueError:
        mode_id = preset
    draft = _draft_contexts[(str(user.id), context.chat_id)]
    draft.update(agent_mode=mode_id, agent_preset=preset)
    draft.pop("pending_mode_defaults", None)
    _session_value(context.session, "context_state", {}).update(
        agent_mode=mode_id, agent_preset=preset,
    )


def _rewrite_public_agent_preset_fields(
    body: bytes, context: Optional[DshChatContext] = None
) -> Optional[bytes]:
    """Remove session preset fields outside WangH's public modes."""

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None

    if not _project_public_agent_preset_fields(payload, context):
        return body
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")


def _project_public_agent_preset_fields(
    payload: object, context: Optional[DshChatContext] = None
) -> bool:
    """Project presets in an already decoded response without another JSON pass."""

    changed = False

    def visit(value: object) -> None:
        nonlocal changed
        if isinstance(value, dict):
            for key, item in list(value.items()):
                if key in {"agentPreset", "agent_preset"} and isinstance(item, str):
                    try:
                        projected = _public_dsh_agent_preset(item, context)
                    except ValueError:
                        del value[key]
                        changed = True
                    else:
                        if projected != item:
                            value[key] = projected
                            changed = True
                else:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(payload)
    return changed


def _managed_catalog_profile(model_id: str, model: dict) -> dict:
    """Build a selectable DSH route with the same native overrides as dispatch."""

    protocol = protocol_for_model(model)
    relay_base_url = (
        f"{AGENT_HARNESS_PUBLIC_GATEWAY_URL.rstrip('/')}" "/api/v1/wanglab/agents/relay"
    )
    if protocol == "google-generative-ai":
        relay_base_url = f"{relay_base_url}/v1beta"

    route_overrides, model_overrides = _dsh_profile_overrides(model)
    if not is_image_model(model):
        # Shared catalog routes carry no account preferences. Reset the prior
        # model-owned policy; execution binds a separate run-owned route.
        route_overrides["requestImagePixelBudget"] = 2048 * 2048
    model_profile = {
        "id": model_id,
        "name": str(model.get("name") or model_id).strip() or model_id,
    }
    declared_input = _declared_input_modalities(model)
    if declared_input is not None:
        model_profile["input"] = declared_input
    catalog_provider = _pi_ai_catalog_provider(model)
    catalog_model_id = _dsh_catalog_model_id(model_id, model)
    model_profile["requestModelId"] = catalog_model_id
    if catalog_provider is not None:
        model_profile["catalogModelId"] = catalog_model_id
    if _has_explicit_context_window(model):
        model_profile["contextWindow"] = _model_context_window(model_id, model)
    model_profile.update(model_overrides)
    if declared_input is not None:
        model_profile["input"] = declared_input
    if is_image_model(model):
        model_profile["reasoningEfforts"] = False

    profile = {
        **route_overrides,
        "displayName": str(model.get("name") or model_id).strip() or model_id,
        **({"imageGeneration": True} if is_image_model(model) else {}),
        "api": protocol,
        "baseURL": relay_base_url,
        # This route exists for catalog/selection only. Native prompts enter
        # WangH admission and receive a run-scoped credential before dispatch.
        "apiKeyEnv": "WANGLAB_DSH_CATALOG_ONLY",
        "models": [model_profile],
    }
    if catalog_provider is not None:
        profile["catalogProvider"] = catalog_provider
    return profile


def _contains_profile(actual: object, expected: object) -> bool:
    """Compare a requested settings fragment against schema-materialized data."""

    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _contains_profile(actual[key], value)
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(
                _contains_profile(actual_item, expected_item)
                for actual_item, expected_item in zip(actual, expected)
            )
        )
    return actual == expected


async def _target_rpc(
    target: DshProxyTarget,
    method: str,
    payload: dict,
    *,
    rpc_id: str,
) -> dict:
    """Call one private DSH RPC while keeping its route key server-side."""

    envelope = remote_request(method, payload, rpc_id)
    session = await _get_proxy_session()
    headers = {
        **target.headers,
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
    }
    async with session.post(
        _upstream_url(target, f"api/{envelope['method']}", ""),
        headers=headers,
        data=json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode(
            "utf-8"
        ),
        timeout=aiohttp.ClientTimeout(total=12),
        # This RPC is decoded here; the shared session otherwise preserves
        # compressed bytes for transparent browser asset forwarding.
        auto_decompress=True,
    ) as response:
        raw = await response.read()
    if response.status != status.HTTP_200_OK:
        raise RuntimeError(f"DSH {method} returned HTTP {response.status}")
    try:
        decoded = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise RuntimeError(f"DSH {method} returned invalid JSON") from error
    result = decoded.get("result") if isinstance(decoded, dict) else None
    if not isinstance(result, dict) or result.get("ok") is not True:
        rpc_error = result.get("error") if isinstance(result, dict) else None
        code = (
            rpc_error.get("code") if isinstance(rpc_error, dict) else "invalid-response"
        )
        message = rpc_error.get("message") if isinstance(rpc_error, dict) else ""
        raise HarnessRpcError(method, rpc_error if isinstance(rpc_error, dict) else {
            "code": code, "message": message,
        })
    value = result.get("value")
    return value


def _prepare_managed_model_routes(
    request: Request, user, *, shared: bool
) -> tuple[dict[str, dict], str]:
    """Read current catalog policy and encode the complete native route signature."""

    authorized = (
        _managed_model_catalog(request)
        if shared
        else _authorized_model_catalog(request, user)
    )
    expected = {
        managed_dsh_provider_name(model_id): _managed_catalog_profile(model_id, model)
        for model_id, model in authorized.items()
    }
    signature = json.dumps(
        expected, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return expected, signature


async def _sync_managed_model_routes(
    request: Request,
    user,
    context: DshChatContext,
    *,
    target: DshProxyTarget | None = None,
) -> None:
    """Make the user's live DSH catalog match authorized OpenWebUI models."""

    if target is None:
        target = await _resolve_target(
            request,
            user,
            context_id=context.terminal_context_id,
            affinity_key=context.harness_session_id,
            agent_session=context.session,
        )
    shared = target.policy_id == "shared-dsh"
    expected, signature = await asyncio.to_thread(
        _prepare_managed_model_routes, request, user, shared=shared
    )
    loop_id = id(asyncio.get_running_loop())
    lock_key = (
        loop_id,
        "shared" if shared else str(user.id),
        "shared" if shared else target.context_id,
        target.base_url,
    )
    completed = _catalog_sync_completed.get(lock_key)
    if completed is not None and completed[0] == signature:
        return
    task_key = (*lock_key, signature)
    task = _catalog_sync_tasks.get(task_key)
    if task is None:
        task = asyncio.create_task(_reconcile_managed_model_routes(target, expected, signature, lock_key))
        _catalog_sync_tasks[task_key] = task

        def finished(completed_task):
            if _catalog_sync_tasks.get(task_key) is completed_task:
                _catalog_sync_tasks.pop(task_key, None)
            # A navigation may cancel every waiter while the bounded RPC finishes.
            if not completed_task.cancelled():
                completed_task.exception()

        task.add_done_callback(finished)
    # Concurrent startup requests share failures as well as successes. A closed
    # browser request must not cancel another request's settings reconciliation.
    await asyncio.shield(task)


async def _reconcile_managed_model_routes(target, expected, signature, lock_key) -> None:
    """Serialize different catalog revisions while identical callers share one task."""
    lock = _catalog_sync_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        completed = _catalog_sync_completed.get(lock_key)
        if completed is not None and completed[0] == signature:
            return
        for attempt in range(5):
            described = await _target_rpc(
                target,
                "settings.describe",
                {},
                rpc_id=f"wangh-model-catalog:describe:{attempt}:{uuid.uuid4().hex}",
            )
            namespace = next(
                (
                    item
                    for item in described.get("namespaces", [])
                    if isinstance(item, dict) and item.get("ns") == "llm-pi-ai"
                ),
                None,
            )
            if not isinstance(namespace, dict):
                raise RuntimeError('DSH settings namespace "llm-pi-ai" is unavailable')
            value = namespace.get("value")
            providers = value.get("providers") if isinstance(value, dict) else {}
            providers = providers if isinstance(providers, dict) else {}
            ops = [
                {"op": "unset", "path": ["providers", provider]}
                for provider in providers
                if (
                    provider.startswith("wanglab-model-")
                    or provider == "wanglab-openwebui"
                )
                and provider not in expected
            ]
            ops.extend(
                {
                    "op": "set",
                    "path": ["providers", provider],
                    "value": profile,
                }
                for provider, profile in expected.items()
                if not _contains_profile(providers.get(provider), profile)
            )
            if not ops:
                _catalog_sync_completed[lock_key] = (signature, time.monotonic())
                return
            try:
                await _target_rpc(
                    target,
                    "settings.mutate",
                    {
                        "ns": "llm-pi-ai",
                        "ops": ops,
                        "expectedRevision": namespace.get("revision"),
                    },
                    rpc_id=f"wangh-model-catalog:mutate:{attempt}:{uuid.uuid4().hex}",
                )
                _catalog_sync_completed[lock_key] = (signature, time.monotonic())
                return
            except RuntimeError as error:
                if not any(code in str(error) for code in ("settings/conflict", "settings-conflict")) or attempt == 4:
                    raise


async def _ensure_model_catalog(
    request: Request,
    user,
    context: DshChatContext,
    *,
    target: DshProxyTarget | None = None,
) -> DshProxyTarget:
    """Refresh policy rows and register their selectable native DSH routes."""

    if target is None:
        target = await _resolve_target(
            request,
            user,
            context_id=context.terminal_context_id,
            affinity_key=context.harness_session_id,
            agent_session=context.session,
        )
    try:
        await _sync_managed_model_routes(
            request,
            user,
            context,
            target=target,
        )
    except Exception:
        # Keep the last good DSH settings document on transient failures.
        log.warning("Could not synchronize WangH models into DSH", exc_info=True)
    return target


async def _select_initial_context_model(
    target: DshProxyTarget,
    request: Request,
    user,
    context: DshChatContext,
) -> dict:
    """Select the OpenWebUI chat model after DSH creates its native session."""

    model_id = str(_session_value(context.session, "model_id") or "").strip()
    if not model_id:
        model_id = _chat_model_id(context.chat)
    authorized = await asyncio.to_thread(_authorized_model_catalog, request, user)
    model_id = _resolve_authorized_model_id(authorized, model_id)
    if not model_id:
        raise PermissionError("WanglabAI chat model is unavailable in DSH")
    selection_payload = {
        "sessionId": context.harness_session_id,
        "provider": managed_dsh_provider_name(model_id),
        "model": model_id,
    }
    value = await _target_rpc(
        target,
        "session.selectModel",
        selection_payload,
        rpc_id=f"wangh-initial-model:{context.chat_id}:{uuid.uuid4().hex}",
    )
    selected = value.get("selected")
    if not isinstance(selected, dict):
        raise RuntimeError("DSH session.selectModel returned no selected model")
    if not _session_value(context.session, "id"):
        _update_ephemeral_draft(
            str(user.id), context.chat_id, model_id=model_id,
            initialized_model_id=model_id,
        )
    resolved_effort = str(selected.get("reasoningEffort") or "").strip()
    if resolved_effort:
        await asyncio.to_thread(_remember_reasoning_effort, user, model_id, resolved_effort)
    return selected


def _stable_prompt_ids(user_id: str, chat_id: str, rpc_id: str) -> tuple[str, str]:
    seed = f"wangh-dsh:{user_id}:{chat_id}:{rpc_id}"
    assistant_id = str(uuid.uuid5(uuid.NAMESPACE_URL, seed))
    user_message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{seed}:user"))
    return user_message_id, assistant_id


_DSH_IMAGE_MEDIA_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)
_DSH_MAX_IMAGE_BYTES = MAX_UPLOAD_BYTES
_DSH_MAX_IMAGES_PER_PROMPT = MAX_COMPOSER_FILES
_DSH_MAX_PROMPT_IMAGE_BYTES = _DSH_MAX_IMAGE_BYTES * _DSH_MAX_IMAGES_PER_PROMPT


def _prompt_content(
    content: object, *, allow_convertible_images: bool = False, allow_empty: bool = False
) -> tuple[str, list[dict], Optional[str]]:
    """Validate native DSH text/image blocks without changing their wire shape.

    DSH owns attachment persistence and provider-specific image conversion after
    admission. Native prompt admission may additionally accept HEIC/AVIF wire
    copies for intrinsic PNG compatibility conversion after these intake checks.
    """

    if isinstance(content, list) and not content and allow_empty:
        return "", [], None
    if not isinstance(content, list) or not content:
        return "", [], "PROMPT_EMPTY"
    chunks: list[str] = []
    normalized: list[dict] = []
    image_count = 0
    file_count = 0
    receipts: set[str] = set()
    image_bytes = 0
    for part in content:
        if not isinstance(part, dict):
            return "", [], "PROMPT_BLOCK_INVALID"
        kind = str(part.get("type") or "")
        if kind == "text":
            value = part.get("text")
            if not isinstance(value, str):
                return "", [], "PROMPT_TEXT_INVALID"
            chunks.append(value)
            normalized.append({"type": "text", "text": value})
        elif kind == "image":
            media_type = str(part.get("mediaType") or "").strip().lower()
            if media_type == "image/jpg":
                media_type = "image/jpeg"
            if media_type not in _DSH_IMAGE_MEDIA_TYPES and not (
                allow_convertible_images and media_type in CONVERTIBLE_IMAGE_MEDIA_TYPES
            ):
                return "", [], "UNSUPPORTED_IMAGE_TYPE"
            data = part.get("data")
            if not isinstance(data, str) or not data.strip():
                return "", [], "INVALID_IMAGE"
            compact = "".join(data.split())
            compact += "=" * (-len(compact) % 4)
            try:
                decoded = base64.b64decode(compact, validate=True)
            except (binascii.Error, ValueError):
                return "", [], "INVALID_IMAGE"
            if not decoded:
                return "", [], "INVALID_IMAGE"
            image_count += 1
            image_bytes += len(decoded)
            if image_count > _DSH_MAX_IMAGES_PER_PROMPT:
                return "", [], "TOO_MANY_IMAGES"
            if len(decoded) > _DSH_MAX_IMAGE_BYTES:
                return "", [], "IMAGE_TOO_LARGE"
            if image_bytes > _DSH_MAX_PROMPT_IMAGE_BYTES:
                return "", [], "IMAGES_TOO_LARGE"
            image = {
                "type": "image",
                "mediaType": media_type,
                "data": base64.b64encode(decoded).decode("ascii"),
            }
            name = part.get("name")
            if isinstance(name, str) and name.strip():
                image["name"] = name.strip()
            normalized.append(image)
        elif kind == "file":
            receipt_id = part.get("receiptId")
            if (set(part) != {"type", "receiptId"} or not isinstance(receipt_id, str)
                or not receipt_id or len(receipt_id) > 256 or receipt_id in receipts):
                return "", [], "PROMPT_FILE_INVALID"
            receipts.add(receipt_id)
            file_count += 1
            normalized.append({"type": "file", "receiptId": receipt_id})
        else:
            return "", [], "PROMPT_BLOCK_INVALID"
        if image_count + file_count > MAX_COMPOSER_FILES:
            return "", [], "TOO_MANY_FILES"
    text = "".join(chunks)
    if not text.strip() and image_count + file_count == 0:
        return "", [], "PROMPT_EMPTY"
    return text, normalized, None


def _dsh_scope_key(context: DshChatContext) -> tuple[str, str]:
    user_id = _session_value(context.session, "user_id") or _chat_value(
        context.chat, "user_id", ""
    )
    return str(user_id or ""), str(context.chat_id)


def _dsh_allowed_session_ids(context: DshChatContext) -> set[str]:
    """Return the root plus DSH descendants observed for this chat."""

    root = context.harness_session_id
    known = _dsh_scope_sessions.setdefault(_dsh_scope_key(context), {root})
    known.add(root)
    return known


def _dsh_allowed_workspace_ids(context: DshChatContext) -> set[str]:
    return _dsh_scope_workspaces.setdefault(_dsh_scope_key(context), set())


def _remember_dsh_workspace(context: DshChatContext, workspace_id: object) -> None:
    value = str(workspace_id or "").strip()
    if value:
        _dsh_allowed_workspace_ids(context).add(value)


def _remember_dsh_session(context: DshChatContext, session_id: object) -> None:
    value = str(session_id or "").strip()
    if not value:
        return
    known = _dsh_allowed_session_ids(context)
    known.add(value)
    # Bound the best-effort index.  The root must always remain available;
    # DSH's durable session.list is the source for repopulating evicted ids.
    if len(known) > _DSH_SCOPE_SESSION_LIMIT:
        root = context.harness_session_id
        for stale in list(known):
            if len(known) <= _DSH_SCOPE_SESSION_LIMIT:
                break
            if stale != root:
                known.remove(stale)


def _scoped_session_allowed(context: DshChatContext, value: object) -> bool:
    candidate = str(value or "").strip()
    return bool(candidate) and candidate in _dsh_allowed_session_ids(context)


def _dsh_subagent_addresses(context: DshChatContext) -> dict[str, tuple[str, str]]:
    return _dsh_scope_subagents.setdefault((*_dsh_scope_key(context), context.harness_session_id), {})


def _scoped_read_session_allowed(context: DshChatContext, session_id: object) -> bool:
    return _scoped_session_allowed(context, session_id) or (
        isinstance(session_id, str) and session_id in _dsh_subagent_addresses(context)
    )


def _scoped_subagent_address_allowed(
    context: DshChatContext, parent_id: str, child_id: str, mode: str,
) -> bool:
    address = _dsh_subagent_addresses(context).get(child_id)
    return address is not None and address[0] == parent_id and (mode == address[1] or mode == "unknown")


def _remember_dsh_subagent_catalog(context: DshChatContext, parent_id: str, entries: object) -> tuple[str, ...]:
    """Index local children from an owned Worker's durable parent projection."""
    if not isinstance(entries, list) or not _scoped_read_session_allowed(context, parent_id):
        return ()
    addresses = _dsh_subagent_addresses(context)
    children = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        child_id, mode = entry.get("id"), entry.get("mode")
        if (isinstance(child_id, str) and child_id and child_id != parent_id
            and mode in ("one-shot", "continuable", "unknown")
            and child_id != context.harness_session_id):
            address = addresses.setdefault(child_id, (parent_id, mode))
            if address[0] == parent_id and (address[1] == mode or "unknown" in (address[1], mode)):
                if address[1] == "unknown":
                    addresses[child_id] = (parent_id, mode)
                children.append(child_id)
    return tuple(children)


def _remember_dsh_subagent_summary(context: DshChatContext, summary: dict) -> None:
    """Use the Worker's immutable parent header before the live catalog event arrives."""
    if summary.get("origin") == "subagent" and isinstance(summary.get("parentSessionId"), str):
        _remember_dsh_subagent_catalog(context, summary["parentSessionId"], [
            {"id": summary.get("sessionId"), "mode": "unknown"},
        ])


def _workspace_path_is_scoped(context: DshChatContext, value: object) -> bool:
    """Check a DSH host path without trusting a browser-supplied cwd."""

    raw = str(value or "").strip()
    if not raw:
        return False
    root = os.path.realpath(context.workspace_root)
    candidate = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(root, raw))
    try:
        return os.path.commonpath((root, candidate)) == root
    except ValueError:
        # Different drives on Windows (or malformed paths) are outside the
        # project even when a string prefix happens to match.
        return False


def _scope_rpc_error(
    envelope: dict,
    *,
    code: str,
    message: str,
    details: Optional[dict] = None,
) -> Response:
    return _rpc_error(
        envelope.get("rpcId"), code=code, message=message, details=details or {}
    )


def _validate_scoped_rpc_envelope(
    context: DshChatContext,
    envelope: object,
    user,
    *,
    defer_file_scope: bool = False,
) -> Optional[Response]:
    """Reject RPCs that address a session outside the current chat surface."""

    if not isinstance(envelope, dict):
        return _rpc_error(
            "wangh-invalid-rpc",
            code="bad-request",
            message="invalid DSH client-request message",
            details={"issues": []},
        )
    method = envelope.get("method")
    payload = envelope.get("payload")
    if method in {"session.history", "session.page", "session.events", "session.follow"}:
        address = payload.get("address") if isinstance(payload, dict) else None
        if not session_address_allowed(address, lambda item: _scoped_session_allowed(context, item),
            lambda parent, child, mode: _scoped_subagent_address_allowed(context, parent, child, mode)):
            return _scope_rpc_error(envelope, code="session-not-found", message="the requested DSH address is not bound to this chat")
        return None
    if method.startswith(("workspaceFiles.", "terminal.", "job.", "officeToPdf.render")) or method == "userQuestions.answer":
        allowed = (_scoped_read_session_allowed if method in {
            "workspaceFiles.list", "workspaceFiles.read", "workspaceFiles.readBytes", "workspaceFiles.stat", "workspaceFiles.search", "officeToPdf.render",
        } else _scoped_session_allowed)
        if not isinstance(payload, dict) or not allowed(context, payload.get("sessionId")):
            return _scope_rpc_error(envelope, code="session-not-found", message="the requested DSH resource is not bound to this chat")
        if method.startswith(("workspaceFiles.", "officeToPdf.render")) and method != "workspaceFiles.search" and not defer_file_scope:
            options = payload.get("options")
            base = options.get("baseFile") if isinstance(options, dict) else None
            if not workspace_path_allowed(context.workspace_root, payload.get("path"), base):
                if method.startswith("workspaceFiles."):
                    return _rpc_error(envelope.get("rpcId"), code="workspace-file/outside-workspace",
                        message="File access is limited to the current workspace", details={"path": payload.get("path")})
                return _scope_rpc_error(envelope, code="file-outside-workspace", message="file access is limited to the current conversation workspace")
        return None
    if method in {"workspace.unarchiveSession", "workspace.pinSession", "workspace.unpinSession", "goal.get", "goals.get"}:
        if not isinstance(payload, dict) or not _scoped_session_allowed(context, payload.get("sessionId")):
            return _scope_rpc_error(envelope, code="session-not-found", message="the requested DSH session is not bound to this chat")
        return None
    if method in {
        "commands/list", "commands/execute", "fileReferences/list",
        "sessionReferenceResolver/candidates",
    }:
        payload = envelope.get("payload")
        args = payload.get("args") if isinstance(payload, dict) else None
        if (
            envelope.get("type") != "client-request"
            or not isinstance(envelope.get("rpcId"), str)
            or not envelope["rpcId"]
            or not isinstance(args, dict)
        ):
            return _scope_rpc_error(
                envelope,
                code="bad-request",
                message="DSH scoped request is invalid",
                details={"issues": []},
            )
        if not _scoped_session_allowed(context, args.get("agentId")):
            return _scope_rpc_error(
                envelope,
                code="session-not-found",
                message="the requested DSH session is not bound to this chat",
                details={"sessionId": str(args.get("agentId") or "")},
            )
        return None
    if method == "session.refreshTitle":
        return _rpc_error(
            envelope.get("rpcId"),
            code="title-host-owned",
            message="OpenWebUI owns conversation title generation",
            details={},
        )
    if method in _DISABLED_AGENT_PRESET_METHODS:
        payload = envelope.get("payload")
        agent_preset = payload.get("agentPreset") if isinstance(payload, dict) else ""
        return _rpc_error(
            envelope.get("rpcId"),
            code="agent-preset-read-only",
            message=(
                "WangH exposes fixed Chat and Work modes; select extra extensions "
                "for the conversation"
            ),
            details={
                "agentPreset": str(agent_preset or ""),
                "reason": "custom agent presets are disabled",
            },
        )
    if method not in _SESSION_SCOPED_RPC_METHODS:
        return None
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return _rpc_error(
            envelope.get("rpcId"),
            code="bad-request",
            message="DSH RPC payload is invalid",
            details={"issues": []},
        )
    if method in _SUBAGENT_RPC_METHODS:
        parent = payload.get("parentSessionId")
        if not _scoped_session_allowed(context, parent):
            return _scope_rpc_error(
                envelope,
                code="session-not-found",
                message="the requested DSH parent session is not bound to this chat",
                details={"parentSessionId": str(parent or "")},
            )
        child = payload.get("childSessionId")
        # DSH validates direct-child ownership.  We only require a non-empty
        # child id here so a freshly-created child can make its first request;
        # an arbitrary id cannot read data because DSH returns subagent-not-found.
        if method != "subagent.list" and child is not None and not str(child).strip():
            return _scope_rpc_error(
                envelope,
                code="bad-request",
                message="DSH child session id is invalid",
                details={"issues": []},
            )
    elif method in _SESSION_ID_REQUIRED_RPC_METHODS:
        requested = payload.get("sessionId")
        if requested is None:
            return _scope_rpc_error(
                envelope,
                code="bad-request",
                message="DSH RPC sessionId is required in a chat-scoped surface",
                details={"issues": []},
            )
        allowed = (_scoped_read_session_allowed if method in {"session.projections", "session.attachment"}
            else _scoped_session_allowed)
        if not allowed(context, requested):
            return _scope_rpc_error(
                envelope,
                code="session-not-found",
                message="the requested DSH session is not bound to this chat",
                details={"sessionId": str(requested)},
            )
    elif method in _OPTIONAL_SESSION_ID_RPC_METHODS:
        requested = payload.get("sessionId")
        if requested is not None and not _scoped_session_allowed(context, requested):
            return _scope_rpc_error(
                envelope,
                code="session-not-found",
                message="the requested DSH session is not bound to this chat",
                details={"sessionId": str(requested)},
            )
    elif method == "session.create":
        requested = payload.get("sessionId")
        # A chat surface owns one canonical root.  DSH fork/subagent APIs are
        # the only supported way to create descendants, so a guessed id cannot
        # create a second unbound root through the proxy.
        if requested is not None and str(requested) != context.harness_session_id:
            return _scope_rpc_error(
                envelope,
                code="session-not-found",
                message="the requested DSH session is not bound to this chat",
                details={"sessionId": str(requested)},
            )

    if method in {
        "workspace.rename",
        "workspace.delete",
        "workspace.insertBefore",
        "workspace.insertSessionBefore",
    }:
        workspace_id = payload.get("workspaceId")
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            return _scope_rpc_error(
                envelope,
                code="workspace-not-found",
                message="a DSH workspace id is required",
                details={"workspaceId": str(workspace_id or "")},
            )
        if workspace_id.strip() not in _dsh_allowed_workspace_ids(context):
            return _scope_rpc_error(
                envelope,
                code="workspace-not-found",
                message="the requested DSH workspace is not bound to this project",
                details={"workspaceId": workspace_id},
            )

    # Directory/workspace mutations are still DSH-native, but their path must
    # remain in this chat's project root.  DSH performs the actual filesystem
    # authorization after this WangH tenant check.
    if method in {
        "host.listDirectory",
        "host.createDirectory",
        "host.readFile",
        "host.openPath",
        "workspace.create",
    }:
        path = payload.get("path")
        if path is not None and not _workspace_path_is_scoped(context, path):
            if method == "host.readFile":
                return _scope_rpc_error(
                    envelope,
                    code="file-outside-workspace",
                    message="file access is limited to the current conversation workspace",
                    details={
                        "sessionId": context.harness_session_id,
                        "path": str(path),
                    },
                )
            if method in {"host.listDirectory", "host.createDirectory"}:
                return _scope_rpc_error(
                    envelope,
                    code="directory-outside-workspace",
                    message="directory access is limited to the current conversation workspace",
                    details={
                        "sessionId": context.harness_session_id,
                        "path": str(path),
                    },
                )
            return _scope_rpc_error(
                envelope,
                code="workspace-forbidden",
                message="the requested path is outside this WanglabAI project",
                details={"path": str(path)},
            )
    if method in {"session.create", "agentPreset.select"} and "agentPreset" in payload:
        requested_preset = payload.get("agentPreset")
        try:
            _wire_dsh_agent_preset(requested_preset, user)
        except ValueError:
            return _preset_rpc_error(envelope.get("rpcId"), requested_preset, user)
    return None


def _normalize_scoped_rpc_envelope(
    context: DshChatContext,
    envelope: object,
    user,
) -> object:
    """Scope session discovery, creation and filesystem paths to the owned chat."""

    if not isinstance(envelope, dict):
        return envelope
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return envelope
    method = envelope.get("method")
    if method in {"session.list", "session.search"}:
        allowed = _dsh_allowed_session_ids(context)
        if method == "session.list":
            allowed = allowed | _dsh_subagent_addresses(context).keys()
        return {
            **envelope,
            "payload": {**payload, "sessionIds": sorted(allowed)},
        }
    if method not in {
        "session.create",
        "agentPreset.select",
        "host.listDirectory",
        "host.createDirectory",
        "host.readFile",
        "host.openPath",
        "workspace.create",
    }:
        return envelope
    normalized = dict(payload)
    if "agentPreset" in normalized:
        normalized["agentPreset"] = _wire_dsh_agent_preset(
            normalized["agentPreset"], user
        )
    if method in _OPTIONAL_SESSION_ID_RPC_METHODS and "sessionId" not in normalized:
        normalized["sessionId"] = context.harness_session_id
    if method == "session.create":
        normalized["sessionId"] = context.harness_session_id
        normalized["cwd"] = context.workspace_root
        normalized["permissionPreset"] = _default_terminal_permission(user)
        pending = _workspace_initialization(user, context)
        if pending is not None:
            permission = pending["values"].get("permissions", {}).get("currentValue")
            if permission in {"read-only", "workspace-write", "danger-full-access"}:
                normalized["permissionPreset"] = permission
        normalized.pop("workspaceId", None)
        if "agentPreset" not in normalized:
            mode_id = _session_agent_mode(context)
            if not mode_id:
                mode_id, _ = _default_agent_mode(user)
            normalized["agentPreset"] = _wire_dsh_agent_preset(mode_id, user)
    if method in {
        "host.listDirectory",
        "host.createDirectory",
        "host.readFile",
        "host.openPath",
        "workspace.create",
    }:
        raw_path = normalized.get("path")
        if method == "host.listDirectory" and not isinstance(raw_path, str):
            normalized["path"] = context.workspace_root
        elif isinstance(raw_path, str):
            raw_path = raw_path.strip()
            if raw_path and not os.path.isabs(raw_path):
                normalized["path"] = os.path.join(context.workspace_root, raw_path)
    return {**envelope, "payload": normalized}


def _filter_scoped_json_response(
    path: str,
    body: bytes,
    context: DshChatContext,
) -> Optional[dict]:
    """Decode and scope directory rows before projecting their public values."""

    normalized = path.strip("/")
    if normalized not in {
        "api/session.list",
        "api/session.search",
        "api/workspace.list",
    }:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    result = payload.get("result")
    if not isinstance(result, dict) or result.get("ok") is not True:
        return None
    value = result.get("value")
    if not isinstance(value, dict):
        return None
    session_id = context.harness_session_id
    if normalized in {"api/session.list", "api/session.search"}:
        items = value.get("items")
        if isinstance(items, list):
            if normalized == "api/session.list":
                for item in items:
                    if not isinstance(item, dict) or not _scoped_read_session_allowed(context, item.get("sessionId")):
                        continue
                    block = item.get("projections", {})
                    _remember_dsh_subagent_catalog(context, item["sessionId"],
                        block.get("values", {}).get("subagentCatalog"))
            allowed = _scoped_read_session_allowed if normalized == "api/session.list" else _scoped_session_allowed
            value["items"] = [
                item for item in items if isinstance(item, dict) and allowed(context, item.get("sessionId"))
            ]
    else:
        allowed = _dsh_allowed_session_ids(context)
        items = value.get("items")
        if isinstance(items, list):
            scoped_items = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                item_sessions = item.get("sessionIds")
                if isinstance(item_sessions, list):
                    item["sessionIds"] = [
                        item_id for item_id in item_sessions if str(item_id) in allowed
                    ]
                item_path = item.get("path")
                # Keep the project root *and every descendant workspace*,
                # including empty folders.  The old equality check admitted
                # only the root itself, which made a newly-created DSH folder
                # disappear until it had a session attached to it.
                in_project = isinstance(item_path, str) and _workspace_path_is_scoped(
                    context, item_path
                )
                if in_project or item.get("sessionIds"):
                    scoped_items.append(item)
                    _remember_dsh_workspace(context, item.get("workspaceId"))
            value["items"] = scoped_items
        archived = value.get("archivedSessionIds")
        if isinstance(archived, list):
            value["archivedSessionIds"] = [
                item_id for item_id in archived if str(item_id) in allowed
            ]
    return payload


def _remember_scoped_rpc_response(
    path: str,
    body: bytes,
    context: DshChatContext,
) -> None:
    """Record DSH child ids without making WangH a second history store."""

    normalized = path.strip("/")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(payload, dict):
        return
    result = payload.get("result")
    value = result.get("value") if isinstance(result, dict) else None
    if not isinstance(result, dict) or result.get("ok") is not True:
        return
    if normalized == "api/session.fork" and isinstance(value, dict):
        _remember_dsh_session(context, value.get("sessionId"))


async def _copy_branch_workspace(
    request: Request, user, context: DshChatContext, body: bytes,
) -> tuple[bool, Optional[Response]]:
    """Give a branch of a chat outside any folder its own copy of the files.

    Folder and project branches keep sharing that workspace. Returns whether
    the branch is independent and an RPC error when the copy failed.
    """
    try:
        envelope = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, None
    result = envelope.get("result") if isinstance(envelope, dict) else None
    if not isinstance(result, dict) or result.get("ok") is not True:
        return False, None
    child_id = (result.get("value") or {}).get("sessionId")
    if (
        not isinstance(child_id, str) or not child_id or child_id == context.chat_id
        or _chat_value(context.chat, "folder_id") not in (None, "")
        or _chat_value(context.chat, "project_id") is not None
        or _stored_workspace_folder_id(context) is not None
    ):
        return False, None
    from open_webui.routers.agent_files import _proxy_json, _request_with
    from open_webui.utils.agent_workspace import conversation_execution_root

    user_id = str(user.id)
    owners = (
        _chat_value(context.chat, "user_id"),
        _session_value(context.session, "user_id"),
    )
    if any(owner is not None and str(owner) != user_id for owner in owners):
        return True, _rpc_error(
            envelope.get("rpcId"), code="forbidden",
            message="Conversation files are not available to this user", details={},
        )
    source = conversation_execution_root(
        None, user_id, context.chat_id, _session_value(context.session, "context_state", {})
    )
    destination = conversation_workspace_path(None, user_id, child_id)
    copy = _request_with(
        request, method="POST",
        body=json.dumps({"source": source, "destination": destination}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        # The executor copy is idempotent and quota-checked; a retried fork
        # reuses completed entries instead of duplicating them.
        await _proxy_json(copy, user, "files/import")
    except HTTPException as error:
        log.warning("Could not copy branch files for chat %s: %s", context.chat_id, error.detail)
        message = (
            "Not enough workspace storage to copy this conversation's files"
            if error.status_code in {413, 507}
            else "WanglabAI could not copy this conversation's files"
        )
        return True, _rpc_error(envelope.get("rpcId"), code="internal", message=message, details={})
    return True, None


def _persist_forked_chat(
    body: bytes,
    context: DshChatContext,
    user,
    target: DshProxyTarget,
    independent_workspace: bool = False,
) -> Optional[Response]:
    """Publish a successful native fork before allowing the browser to navigate."""

    envelope = json.loads(body)
    result = envelope.get("result", {})
    if result.get("ok") is not True:
        return None
    child_id = result.get("value", {}).get("sessionId")
    if not isinstance(child_id, str) or not child_id or child_id == context.harness_session_id:
        raise ValueError("DSH returned an invalid fork session")
    try:
        Chats.insert_dsh_fork(
            user_id=str(user.id),
            source_chat_id=context.chat_id,
            harness_session_id=child_id,
            harness_worker_url=target.base_url.removesuffix("/agent"),
            workspace_root=context.workspace_root,
            independent_workspace=independent_workspace,
        )
    except Exception:
        log.exception("Could not publish DSH fork %s for chat %s", child_id, context.chat_id)
        return _rpc_error(
            envelope.get("rpcId"),
            code="internal",
            message="WanglabAI could not save the conversation branch",
            details={},
        )
    return None


def _active_dsh_run_for_context(context: DshChatContext, user, session_id: str):
    """Resolve the active WangH run that owns a DSH session, if any.

    Queue/steer are DSH operations, not new WangH turns.  The lookup is kept
    tenant- and chat-scoped so forwarding an active-session prompt cannot be
    used to reach another user's AgentRun.
    """

    try:
        session = Agents.get_session_by_harness_id(session_id, str(user.id))
    except Exception:
        # A lightweight API/unit environment may not have the Agent tables
        # mounted yet.  Treat that as "no live run" and let normal admission
        # create the durable row; production databases always take this path.
        log.debug("Unable to inspect active DSH run", exc_info=True)
        return None
    if session is None or not session.current_run_id:
        return None
    if session.project_id != _session_value(context.session, "project_id"):
        return None
    try:
        run = Agents.get_run(session.current_run_id, user_id=str(user.id))
    except Exception:
        log.debug("Unable to load active DSH run", exc_info=True)
        return None
    if run is None or run.chat_id != context.chat_id:
        return None
    if run.harness_session_id != session_id or run.status not in ACTIVE_RUN_STATUSES:
        return None
    # A queued worker has not necessarily created the DSH session yet.  DSH
    # owns queue/steer once its worker is connected; let the normal admission
    # path report a deterministic busy response until then.
    if run.status not in {"leased", "running"}:
        return None
    return run


async def _forward_active_dsh_prompt(
    request: Request,
    user,
    context: DshChatContext,
    envelope: dict,
    run,
) -> Response:
    """Forward queue/steer to the live DSH session without creating a run.

    DSH remains authoritative for queue ordering, steer semantics, history and
    usage.  The existing AgentRun's relay credentials and executor consume the
    resulting events, so the additional prompt is still charged by the same
    New API/usage finalizer and never bypasses WangH tenant checks.
    """

    if (_session_value(run, "config", {}) or {}).get("dsh_command"):
        return _rpc_error(
            envelope.get("rpcId"),
            code="agent-busy",
            message="Compaction must finish before another prompt can start",
            details={"reason": "compaction"},
        )
    target = await _resolve_target(
        request,
        user,
        context_id=context.terminal_context_id,
        affinity_key=context.harness_session_id,
        agent_session=context.session,
    )
    session = await _get_proxy_session()
    url = _upstream_url(target, "api/session/prompt", "")
    headers = {
        **target.headers,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Session-Id": run.harness_session_id,
    }
    body = json.dumps(remote_request("session.prompt", envelope["payload"], envelope["rpcId"]),
        ensure_ascii=True, separators=(",", ":")).encode()
    try:
        async with session.post(url, data=body, headers=headers) as upstream:
            response_body = await upstream.read()
            response_headers = _response_headers(upstream.headers)
            response_headers["Cache-Control"] = "private, no-store"
            response_headers["Content-Type"] = "application/json"
            return Response(
                content=response_body,
                status_code=upstream.status,
                headers=response_headers,
            )
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        if target.direct:
            invalidate_agent_runtime_route(
                target.connection,
                user_id=user.id,
                policy_id=target.policy_id,
                context_id=target.context_id,
            )
        log.info(
            "DSH active prompt forwarding unavailable for run %s: %s", run.id, error
        )
        # The browser redelivers carrier failures with the same requestId;
        # DSH admission deduplicates it, so this must not be a final rejection.
        return _rpc_error(
            envelope.get("rpcId"),
            code="gateway/internal",
            message="WanglabAI conversation runtime is reconnecting",
            details={},
        )


async def _attach_referenced_conversations(user, context: DshChatContext, content: list) -> list:
    """Replace `@` conversation mentions with bounded transcripts of authorized chats.

    Only the owner's other conversations in this chat's folder tree are read;
    any other id rejects the whole prompt before it reaches a shared worker.
    """
    from open_webui.routers.chats import _conversation_snapshot, _owned_chat_context
    from open_webui.utils.conversation_references import (
        MAX_REFERENCES, ConversationReferenceError, reference_targets, referenced_ids,
        render_transcript, strip_reference_mentions,
    )

    ids = referenced_ids(content)
    if not ids:
        return content
    if len(ids) > MAX_REFERENCES:
        raise ConversationReferenceError(f"At most {MAX_REFERENCES} conversations can be referenced at once")
    targets = {
        target.chat_id: target
        for target in await asyncio.to_thread(
            reference_targets, str(user.id), context.chat_id, _stored_workspace_folder_id(context), "",
            limit=len(ids), ids=set(ids),
        )
    }
    if any(chat_id not in targets for chat_id in ids):
        raise ConversationReferenceError("Only conversations in this folder can be referenced")
    transcripts = []
    for chat_id in ids:
        try:
            chat, session = await asyncio.to_thread(_owned_chat_context, chat_id, str(user.id))
            snapshot = await _conversation_snapshot(
                chat, session, None, attachment_base_url=f"/api/v1/chats/{quote(chat_id, safe='')}/attachments",
            )
        except HTTPException as error:
            raise ConversationReferenceError("The referenced conversation could not be read") from error
        transcripts.append({"type": "text", "text": render_transcript(targets[chat_id].title, snapshot["messages"])})
    titles = {chat_id: target.title for chat_id, target in targets.items()}
    return [*strip_reference_mentions(content, titles), *transcripts]


async def _handoff_scoped_prompt(
    request: Request,
    user,
    context: DshChatContext,
    envelope: object,
    *,
    edit_before_seq: Optional[int] = None,
    edit_selection: Optional[dict] = None,
    edit_capabilities: Optional[dict] = None,
    retained_files: Optional[dict[str, dict]] = None,
    retained_images: Optional[dict[int, str]] = None,
) -> Response:
    """Admit one native DSH prompt through WangH's durable AgentRun path."""

    if not isinstance(envelope, dict):
        return _rpc_error(
            "wangh-invalid-rpc",
            code="bad-request",
            message="invalid DSH client-request message",
            details={"issues": []},
        )
    rpc_id = envelope.get("rpcId")
    if not isinstance(rpc_id, str) or not rpc_id:
        return _rpc_error(
            "wangh-invalid-rpc",
            code="bad-request",
            message="session.prompt rpcId must be a non-empty string",
            details={"issues": []},
        )
    if (
        envelope.get("type") != "client-request"
        or envelope.get("method") != "session.prompt"
    ):
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="request is not a session.prompt client request",
            details={"issues": []},
        )
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="session.prompt payload is invalid",
            details={"issues": []},
        )
    request_id = payload.get("requestId")
    if not isinstance(request_id, str) or not request_id or len(request_id) > 256:
        return _rpc_error(rpc_id, code="bad-request",
            message="session.prompt requestId must be a non-empty bounded string", details={"issues": []})
    requested_session = str(payload.get("sessionId") or "").strip()
    if not _scoped_session_allowed(context, requested_session):
        return _rpc_error(
            rpc_id,
            code="session-not-found",
            message="the requested DSH session is not bound to this chat",
            details={"sessionId": requested_session or context.harness_session_id},
        )
    mode = payload.get("mode")
    if mode not in {"queue", "steer"}:
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="session.prompt mode must be queue or steer",
            details={"issues": []},
        )
    if "clientTimeZone" in payload and not isinstance(
        payload.get("clientTimeZone"), str
    ):
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="session.prompt clientTimeZone must be a string",
            details={"issues": []},
        )
    edit_model = None
    if edit_selection is not None:
        normalized, edit_model = _normalize_session_model_selection(
            {"payload": edit_selection}, request, user, context
        )
        if edit_model is None:
            return _rpc_error(
                rpc_id, code="model-unavailable",
                message="The selected model is no longer available",
                details={"provider": edit_selection.get("provider"), "model": edit_selection.get("model")},
            )
        edit_selection = normalized["payload"]
    text, prompt_content, attachment_reason = _prompt_content(
        payload.get("content"), allow_convertible_images=True,
        allow_empty=edit_before_seq is None,
    )
    if attachment_reason:
        code = (
            "bad-request"
            if attachment_reason.startswith("PROMPT_")
            else "attachment-error"
        )
        details = (
            {"reason": attachment_reason}
            if code == "attachment-error"
            else {"issues": []}
        )
        return _rpc_error(
            rpc_id,
            code=code,
            message=(
                "DSH prompt attachment is invalid"
                if code == "attachment-error"
                else "session.prompt content is invalid"
            ),
            details=details,
        )
    if not ENABLE_AGENT_RUNTIME:
        return _rpc_error(
            rpc_id,
            code="internal",
            message="WanglabAI Agent runtime is unavailable",
            details={},
        )

    if native_prompt_images_need_conversion(prompt_content):
        try:
            prompt_content = await asyncio.to_thread(
                normalize_native_prompt_images,
                prompt_content,
                max_image_bytes=_DSH_MAX_IMAGE_BYTES,
                max_prompt_image_bytes=_DSH_MAX_PROMPT_IMAGE_BYTES,
            )
        except NativeImageNormalizationError as error:
            return _rpc_error(
                rpc_id,
                code="attachment-error",
                message="DSH prompt attachment is invalid",
                details={"reason": error.reason},
            )

    try:
        context = await _current_draft_workspace_context(user, context)
    except HTTPException as error:
        return _rpc_error(rpc_id, code="session-not-found", message=str(error.detail),
            details={"sessionId": requested_session})
    workspace_binding = _workspace_binding_state(context)

    # Native prompts, including queue/steer during a live run, bypass the
    # legacy credit dependency and must be admitted before forwarding.
    try:
        await asyncio.to_thread(
            ensure_sufficient_credit,
            str(user.id),
            request=request,
            metadata={"chat_id": context.chat_id},
        )
    except HTTPException as error:
        return _rpc_error(
            rpc_id, code="internal", message=str(error.detail), details={}
        )

    try:
        prompt_content = (
            await _commit_retained_edit_files(request, user, context, prompt_content, retained_files)
            if retained_files
            else await _commit_native_prompt_files(
                request, user, context, requested_session, prompt_content, request_id=request_id,
            )
        )
        prompt_content = await _commit_native_prompt_images(
            request, user, context, requested_session, prompt_content,
            request_id=request_id, retained_images=retained_images,
        )
    except HTTPException as error:
        return _rpc_error(rpc_id, code="session/attachment-invalid", message=str(error.detail),
            details={"reason": "FILE_NOT_STAGED"})
    from open_webui.utils.conversation_references import ConversationReferenceError

    if prompt_content:
        try:
            prompt_content = await _attach_referenced_conversations(user, context, prompt_content)
        except ConversationReferenceError as error:
            return _rpc_error(rpc_id, code="bad-request", message=str(error), details={"issues": []})
        from open_webui.utils.user_memory.service import attach_recalled_memory  # user-memory hook

        prompt_content = await attach_recalled_memory(  # user-memory hook
            request, user, context.chat_id, prompt_content, request_id=request_id, mode=mode)
    envelope = {**envelope, "payload": {**payload, "content": prompt_content}}

    # Once a DSH turn is live, queue and steer must go straight to DSH's
    # native session protocol.  Creating a second AgentRun here would either
    # be rejected as a WangH conflict or fork a transcript outside DSH's own
    # queue semantics and cache/usage accounting.
    active_run = _active_dsh_run_for_context(context, user, requested_session)
    if edit_before_seq is not None and active_run is not None:
        return _rpc_error(
            rpc_id,
            code="agent-busy",
            message="Wait for this response to finish before editing",
            details={},
        )
    while active_run is not None and active_run.status in ACTIVE_RUN_STATUSES:
        # A run keeps its model and tools through settlement after turn/end.
        # Only forward queue/steer while the turn itself is still live.
        if (
            active_run.status in {"leased", "running"}
            and active_run.model_id == _session_value(context.session, "model_id")
            and not await asyncio.to_thread(
                Agents.current_turn_has_ended, active_run.id, user_id=user.id
            )
        ):
            return await _forward_active_dsh_prompt(
                request, user, context, envelope, active_run
            )
        if await request.is_disconnected():
            return Response(status_code=499)
        await wait_for_agent_event(active_run.id, timeout=1.0)
        active_run = await asyncio.to_thread(
            Agents.get_run, active_run.id, user_id=user.id
        )

    run = None
    created = False
    was_draft = (
        _is_dsh_draft_id(context.chat_id)
        and _session_value(context.session, "chat_id") is None
    )
    try:
        execution_workspace_root = await _prepare_execution_workspace(request, user, context)
        if was_draft:
            # Credit/file admission can yield while another tab replaces the
            # blank session.  Validation and durable Run creation below are
            # synchronous so a stale root cannot be admitted after that move.
            current = _resolve_chat_context(user, context.chat_id)
            if _workspace_binding_state(current) != workspace_binding:
                return _rpc_error(
                    rpc_id, code="session-not-found",
                    message="Workspace changed before this prompt was admitted",
                    details={"sessionId": requested_session},
                )
        model_id, model = (
            edit_model if edit_model is not None else _model_for_chat(request, user, context)
        )
        input_modalities = _declared_input_modalities(model)
        if (
            input_modalities is not None
            and "image" not in input_modalities
            and any(part["type"] == "image" for part in prompt_content)
        ):
            return _rpc_error(
                rpc_id,
                code="attachment-error",
                message=f'Model "{model_id}" does not support image input.',
                details={"reason": "MODEL_DOES_NOT_SUPPORT_IMAGES"},
            )
        user_message_id, assistant_message_id = _stable_prompt_ids(
            str(user.id), context.chat_id, f"{requested_session}:{request_id}"
        )
        current_message = {
            "id": user_message_id,
            "role": "user",
            "content": (
                text
                if not any(part.get("type") in {"image", "file"} for part in prompt_content)
                else prompt_content
            ),
        }
        mode_id = _session_agent_mode(context)
        if mode_id:
            mode_id, mode_config = _agent_mode(user, mode_id)
        else:
            mode_id, mode_config = _default_agent_mode(user)
        image_options = None
        if is_image_model(model):
            image_options = (
                edit_selection["imageGeneration"] if edit_selection is not None
                else _session_image_options(context, model_id, user, model)
            )
        # Native DSH owns continuation and branch lineage.  The legacy
        # OpenWebUI history projection is intentionally never used as parent.
        parent_message_id = None
        metadata = {
            "user_id": user.id,
            "chat_id": context.chat_id,
            "message_id": assistant_message_id,
            # DSH owns branch/continuation state.  Do not derive a parent from
            # the legacy OpenWebUI history projection.
            "parent_message_id": None,
            "parent_message": current_message,
            "session_id": _session_value(context.session, "id"),
            # Root prompts use the chat-bound id. A native DSH fork/descendant
            # carries its own durable id through the same WangH admission and
            # is attached to the root chat only for ownership/billing.
            "harness_session_id": requested_session,
            # A fork or subagent is materialized on the root session's DSH
            # worker. Preserve that placement when its own AgentRun starts.
            "harness_affinity_key": context.harness_session_id,
            "harness_worker_url": assigned_harness_worker(
                _session_value(context.session, "context_state", {})
            ),
            "project_id": _session_value(context.session, "project_id"),
            "agentPreset": mode_config["base"],
            "agent_mode": mode_id,
            "dsh_native": True,
            "dsh_unmaterialized_draft": was_draft,
            "permission_preset": _default_terminal_permission(user),
            **({"image_generation": image_options} if image_options is not None else {}),
            **({"dsh_edit_before_seq": edit_before_seq} if edit_before_seq is not None else {}),
            **({"dsh_edit_model_selection": edit_selection} if edit_selection is not None else {}),
            **({"dsh_edit_capabilities": edit_capabilities} if edit_capabilities is not None else {}),
            **({"dsh_retained_file_refs": retained_files} if retained_files else {}),
            "api_request": False,
        }
        form_data = {
            "model": model_id,
            "messages": [current_message],
            # Preserve the native DSH request as the durable worker input.  The
            # legacy-shaped message above exists only for WangH admission
            # metadata; it must not become the source used to reconstruct the
            # eventual session.prompt call.
            "dsh_prompt": {
                # Preserve DSH's browser-minted request identity all the way
                # through the durable WangH queue.  Worker retries then append
                # the same user-rpc event instead of manufacturing a second
                # prompt identity at the Agent boundary.
                "requestId": request_id,
                "mode": mode,
                "content": prompt_content,
                **(
                    {"clientTimeZone": payload["clientTimeZone"]}
                    if isinstance(payload.get("clientTimeZone"), str)
                    else {}
                ),
            },
            "metadata": metadata,
        }
        run, created = prepare_agent_run(
            user_id=user.id,
            chat_id=context.chat_id,
            message_id=assistant_message_id,
            model_id=model_id,
            model=model,
            form_data=form_data,
            metadata=metadata,
            api_request=False,
            workspace_root=context.workspace_root,
            execution_workspace_root=execution_workspace_root,
        )
        try:
            # The durable Run is the rollback boundary. Only after it is
            # admitted may a draft become a visible OpenWebUI sidebar row;
            # the worker claims the separate per-user execution slot later.
            context = await _materialize_dsh_draft(context, user, model_id)
            if created and was_draft and getattr(request.app.state, "enable_library", False):
                from open_webui.utils.library.tools import initialize_library_session_context

                context = replace(context, session=initialize_library_session_context(
                    str(user.id), context.chat_id, context.session,
                ))
                from open_webui.utils.library.writing_tools import initialize_writing_session_context

                context = replace(context, session=initialize_writing_session_context(
                    str(user.id), context.chat_id, context.session,
                ))
            if created:
                if (
                    getattr(request.app.state, "local_agent_dispatcher", None)
                    is not None
                ):
                    await enqueue_local_agent_run(request.app, run.id)
                else:
                    await enqueue_agent_run(
                        getattr(request.app.state, "redis", None), run.id
                    )
        except Exception as error:
            if run is not None and created:
                rolled_back = False
                if was_draft:
                    try:
                        rolled_back = Agents.rollback_draft_admission(
                            run.id,
                            user_id=str(user.id),
                            chat_id=context.chat_id,
                        )
                    except Exception:
                        log.warning(
                            "Could not roll back failed DSH draft admission",
                            exc_info=True,
                        )
                if not rolled_back:
                    try:
                        finish_agent_run(
                            {
                                "agent_run_id": run.id,
                                "agent_turn": getattr(run, "current_turn", 1),
                            },
                            "failed",
                            error={"message": str(error)},
                        )
                    except Exception:
                        log.warning(
                            "Could not fail DSH run after handoff error", exc_info=True
                        )
                run = None
                created = False
            raise
        return await _wait_for_prompt_admission(request, user, run, rpc_id)
    except AgentRunConflict as error:
        if error.code == "agent_message_run_terminal" and error.run_id:
            previous = await asyncio.to_thread(Agents.get_run, error.run_id, user_id=user.id)
            if previous is not None:
                return await _wait_for_prompt_admission(request, user, previous, rpc_id)
        return _rpc_error(
            rpc_id,
            code="agent-busy",
            message=str(error),
            details={"reason": error.code},
        )
    except PermissionError as error:
        return _rpc_error(
            rpc_id,
            code="model-unavailable",
            message=str(error),
            details={
                "provider": "wangh",
                "model": str(_session_value(context.session, "model_id") or ""),
            },
        )
    except UnsupportedModelProtocol as error:
        return _rpc_error(
            rpc_id,
            code="model-unavailable",
            message=str(error),
            details={
                "provider": "wangh",
                "model": str(_session_value(context.session, "model_id") or ""),
            },
        )
    except HTTPException as error:
        return _rpc_error(
            rpc_id,
            code="internal",
            message=str(error.detail),
            details={},
        )
    except Exception as error:
        if run is not None and created:
            try:
                finish_agent_run(
                    {
                        "agent_run_id": run.id,
                        "agent_turn": getattr(run, "current_turn", 1),
                    },
                    "failed",
                    error={"message": str(error)},
                )
            except Exception:
                log.warning(
                    "Could not fail DSH run after queue handoff error", exc_info=True
                )
        log.warning("DSH prompt handoff failed for chat %s: %s", context.chat_id, error)
        return _rpc_error(
            rpc_id,
            code="internal",
            message="WanglabAI could not queue this prompt",
            details={},
        )


async def _wait_for_prompt_admission(request: Request, user, run, rpc_id: str) -> Response:
    """Acknowledge the native inbox receipt, or return the worker's rejection."""
    while True:
        receipt = await asyncio.to_thread(
            Agents.get_event_by_dedupe_key,
            run.id,
            "prompt:admission",
            user_id=user.id,
        )
        if receipt is not None:
            if receipt.data["ok"]:
                return _rpc_ok(rpc_id, {"accepted": True})
            error = receipt.data["error"]
            return _rpc_error(
                rpc_id,
                code=error["code"],
                message=error["message"],
                details=error.get("details", {}),
            )
        current = await asyncio.to_thread(Agents.get_run, run.id, user_id=user.id)
        if current is None or current.status in TERMINAL_RUN_STATUSES:
            return _rpc_error(
                rpc_id,
                code="internal",
                message=(
                    (current.error or {}).get("message") if current is not None else None
                ) or "The conversation stopped before accepting this message",
            )
        if await request.is_disconnected():
            # Navigation does not cancel an already durable user request.
            return Response(status_code=499)
        await wait_for_agent_event(run.id, timeout=1.0)


async def _handoff_scoped_compaction(
    request: Request,
    user,
    context: DshChatContext,
    envelope: dict,
) -> Response:
    """Run an authenticated idle compaction through the existing durable queue."""
    rpc_id = envelope["rpcId"]
    if not ENABLE_AGENT_RUNTIME:
        return _rpc_error(
            rpc_id, code="internal", message="WanglabAI Agent runtime is unavailable"
        )
    run = None
    created = False
    try:
        previous = await asyncio.to_thread(
            _active_dsh_run_for_context,
            context,
            user,
            envelope["payload"]["args"]["agentId"],
        )
        # Native idle precedes AgentRun settlement during the late-prompt window.
        # Await that owner before admitting maintenance with a fresh model route.
        while previous is not None and previous.status in ACTIVE_RUN_STATUSES:
            if await request.is_disconnected():
                return Response(status_code=499)
            await wait_for_agent_event(previous.id, timeout=1.0)
            previous = await asyncio.to_thread(
                Agents.get_run, previous.id, user_id=user.id
            )
        execution_workspace_root = await _prepare_execution_workspace(request, user, context)
        model_id, model = _model_for_chat(request, user, context)
        ensure_sufficient_credit(
            str(user.id), request=request, metadata={"chat_id": context.chat_id}
        )
        mode_id = _session_agent_mode(context)
        mode_id, mode_config = (
            _agent_mode(user, mode_id) if mode_id else _default_agent_mode(user)
        )
        _, message_id = _stable_prompt_ids(str(user.id), context.chat_id, rpc_id)
        metadata = {
            "user_id": user.id,
            "chat_id": context.chat_id,
            "message_id": message_id,
            "session_id": _session_value(context.session, "id"),
            "harness_session_id": envelope["payload"]["args"]["agentId"],
            "harness_affinity_key": context.harness_session_id,
            "harness_worker_url": assigned_harness_worker(
                _session_value(context.session, "context_state", {})
            ),
            "project_id": _session_value(context.session, "project_id"),
            "agentPreset": mode_config["base"],
            "agent_mode": mode_id,
            "dsh_native": True,
            "api_request": False,
        }
        run, created = prepare_agent_run(
            user_id=user.id,
            chat_id=context.chat_id,
            message_id=message_id,
            model_id=model_id,
            model=model,
            form_data={
                "model": model_id,
                "dsh_command": {"rpcId": rpc_id, "line": "/compact"},
            },
            metadata=metadata,
            api_request=False,
            workspace_root=context.workspace_root,
            execution_workspace_root=execution_workspace_root,
        )
        if created:
            if getattr(request.app.state, "local_agent_dispatcher", None) is not None:
                await enqueue_local_agent_run(request.app, run.id)
            else:
                await enqueue_agent_run(
                    getattr(request.app.state, "redis", None), run.id
                )
    except AgentRunConflict as error:
        return _rpc_error(
            rpc_id,
            code="agent-busy",
            message=str(error),
            details={"reason": error.code},
        )
    except (PermissionError, UnsupportedModelProtocol) as error:
        return _rpc_error(rpc_id, code="model-unavailable", message=str(error))
    except Exception as error:
        log.exception("DSH compaction could not start")
        if created:
            finish_agent_run(
                {"agent_run_id": run.id, "agent_turn": run.current_turn},
                "failed",
                error={"message": "Compaction could not start"},
            )
        return _rpc_error(
            rpc_id,
            code="internal",
            # HTTPException details here are WangH's own messages; other
            # exceptions can carry internal addresses and stay in the log.
            message=str(error.detail) if isinstance(error, HTTPException) else "Compaction could not start",
        )

    while True:
        current = await asyncio.to_thread(Agents.get_run, run.id, user_id=user.id)
        if current is None:
            return _rpc_error(
                rpc_id,
                code="session-not-found",
                message="Compaction run is unavailable",
            )
        if current.status in TERMINAL_RUN_STATUSES:
            result = await asyncio.to_thread(
                Agents.get_event_by_dedupe_key,
                run.id,
                "command:result",
                user_id=user.id,
            )
            if result is not None:
                return _rpc_ok(rpc_id, result.data)
            return _rpc_error(
                rpc_id,
                code="internal",
                message=(current.error or {}).get("message")
                or "Compaction did not complete",
            )
        if await request.is_disconnected():
            cancelled = await asyncio.to_thread(
                Agents.request_cancel, run_id=run.id, user_id=user.id
            )
            if cancelled is not None:
                await cancel_agent_run(
                    getattr(request.app.state, "redis", None), cancelled
                )
            return Response(status_code=499)
        await wait_for_agent_event(run.id, timeout=1.0)


async def _resolve_terminal_target(
    request: Request | WebSocket,
    user,
    *,
    context_id: str = "default",
    force_refresh: bool = False,
    polling: bool = False,
    existing_only: bool = False,
    gpu: bool = False,
) -> DshProxyTarget:
    """Resolve one user's private execution gateway without exposing credentials."""

    connection = await asyncio.to_thread(get_agent_terminal_connection, request, user)
    policy_id = _policy_id(connection)
    if gpu:
        try:
            direct_route = await gpu_terminal_route(
                connection, user_id=user.id, context_id=context_id, existing_only=existing_only,
            )
        except _WorkspaceExecutorIdle:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise HTTPException(status_code=503, detail="GPU terminal unavailable") from error
        if direct_route is None:
            raise HTTPException(status_code=503, detail="GPU terminal unavailable")
    elif polling or existing_only:
        direct_route = await existing_agent_runtime_route(
            connection, user_id=user.id, policy_id=policy_id, context_id=context_id,
            **({"require_running": True, "force_refresh": force_refresh} if existing_only else {}),
        )
        if polling and direct_route is None:
            raise _WorkspaceExecutorIdle()
    else:
        direct_route = await ensure_agent_runtime(
            connection,
            user_id=user.id,
            context_id=context_id,
            force_refresh=force_refresh,
        )
    if direct_route is not None:
        route_url, route_key = direct_route
        return DshProxyTarget(
            base_url=f"{route_url.rstrip('/')}/agent",
            headers={"Authorization": f"Bearer {route_key}"},
            connection=connection,
            policy_id=policy_id,
            context_id=context_id,
            direct=True,
        )

    # Older or non-Docker Terminals deployments cannot advertise a directly
    # reachable container address.  Keep the same isolation contract through
    # the policy proxy, still with all credentials held by WangH.
    if str(
        connection.get("auth_type") or "bearer"
    ).lower() != "bearer" or not connection.get("key"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WanglabAI conversation runtime is unavailable",
        )
    identity = workspace_key(user.id)
    headers = workspace_headers(
        user.id,
        identity_user_id=identity,
        context_id=context_id,
    )
    headers["Authorization"] = f"Bearer {connection['key']}"
    return DshProxyTarget(
        base_url=f"{agent_terminal_base_url(connection).rstrip('/')}/agent",
        headers=headers,
        connection=connection,
        policy_id=policy_id,
        context_id=context_id,
        direct=False,
    )


_activity_reports: set[asyncio.Task] = set()


def _report_execution_activity(request: Request | WebSocket, user, context_id: str, *, connection=None, gpu: bool = False) -> None:
    """Advance the executor's idle clock for a DSH session request.

    DSH retires a live Agent from the same requests, so the executor and the
    session share one idle clock. Throttled in agent_terminal and run in the
    background: it never provisions and never delays the DSH request.
    """
    async def report() -> None:
        try:
            # The connection lookup reads group membership from the database.
            # Keep it off the request's event loop and out of its latency.
            resolved_connection = (connection if connection is not None else
                await asyncio.to_thread(get_agent_terminal_connection, request, user))
        except Exception:
            # No executor connection for this user or request: nothing to keep alive.
            return
        with suppress(Exception):
            await touch_agent_runtime_activity(
                resolved_connection,
                user_id=user.id,
                policy_id=_policy_id(resolved_connection),
                context_id=context_id,
                **({"gpu": True} if gpu else {}),
            )

    task = asyncio.create_task(report())
    _activity_reports.add(task)
    task.add_done_callback(_activity_reports.discard)


async def _resolve_target(
    request: Request | WebSocket,
    user,
    *,
    context_id: str = "default",
    affinity_key: str = "default",
    agent_session: object | None = None,
    report_activity: bool = True,
) -> DshProxyTarget:
    """Resolve the shared hot DSH gateway."""
    if report_activity:
        _report_execution_activity(request, user, context_id)

    shared_worker = select_harness_worker(
        affinity_key,
        assigned_worker=assigned_harness_worker(
            _session_value(agent_session, "context_state", {})
        ),
    )
    if not shared_worker:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WanglabAI shared DSH pool is not configured",
        )
    try:
        headers = harness_worker_headers()
    except HarnessPoolConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    return DshProxyTarget(
        base_url=f"{shared_worker}/agent",
        headers=headers,
        connection={},
        policy_id="shared-dsh",
        context_id=context_id,
        direct=False,
    )


def _upstream_url(target: DshProxyTarget, path: str, query: str) -> str:
    if (
        "\x00" in path
        or "\\" in path
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise HTTPException(status_code=400, detail="Invalid DSH Web path")
    encoded_path = "/".join(
        quote(part, safe="!$&'()*+,;=:@~") for part in path.split("/")
    )
    url = f"{target.base_url}/{encoded_path}"
    return f"{url}?{query}" if query else url


def _terminal_scope(
    user_id: str, chat_id: str, workspace_root: str | None = None
) -> str:
    """Own terminals by conversation even when project files are shared."""

    return json.dumps([str(user_id), str(chat_id), workspace_root or ""], separators=(",", ":"))


def _terminal_session_id(
    user_id: str,
    chat_id: str,
    workspace_root: str | None = None,
    slot: int = 0,
    *,
    gpu: bool = False,
) -> str:
    """Return a deterministic PTY identity for one conversation tab."""

    scope = _terminal_scope(user_id, chat_id, workspace_root)
    seed = f"wangh:terminal:{scope}"
    if slot:
        seed = f"{seed}:slot:{slot}"
    if gpu:
        seed = f"{seed}:gpu"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))


def _terminal_key(
    user_id: str,
    chat_id: str,
    workspace_root: str | None = None,
    slot: int = 0,
    *,
    gpu: bool = False,
) -> tuple[int, str, str]:
    # Shared project paths never imply shared process or permission ownership.
    scope = _terminal_scope(str(user_id), str(chat_id), workspace_root)
    if slot:
        scope = f"{scope}:slot:{slot}"
    if gpu:
        scope = f"{scope}:gpu"
    return (
        id(asyncio.get_running_loop()),
        str(user_id),
        scope,
    )


def _terminal_slot(value: object) -> int:
    """Validate one browser terminal tab against the executor session limit."""

    if value in (None, ""):
        return 0
    if isinstance(value, bool):
        raise HTTPException(status_code=400, detail="Invalid terminal slot")
    if isinstance(value, int):
        slot = value
    elif isinstance(value, str) and value.isascii() and value.isdecimal():
        slot = int(value)
    else:
        raise HTTPException(status_code=400, detail="Invalid terminal slot")
    if slot < 0 or slot >= _TERMINAL_TAB_LIMIT:
        raise HTTPException(status_code=400, detail="Invalid terminal slot")
    return slot


def _terminal_gpu(value: object) -> bool:
    if value is None or value is False:
        return False
    if value is True or value == "true":
        return True
    raise HTTPException(status_code=400, detail="Invalid terminal device")


async def _terminal_options(request: Request) -> tuple[int, bool]:
    """Read the optional terminal slot and device from the JSON request."""

    read_body = getattr(request, "body", None)
    if not callable(read_body):
        return 0, False
    raw = await read_body()
    if not raw:
        return 0, False
    try:
        payload = json.loads(raw)
    except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise HTTPException(
            status_code=400, detail="Invalid terminal request"
        ) from error
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid terminal request")
    return _terminal_slot(payload.get("slot")), _terminal_gpu(payload.get("gpu"))


def _terminal_coordination_redis(surface):
    """Return the shared async Redis client, or ``None`` in one-worker dev."""

    return getattr(getattr(getattr(surface, "app", None), "state", None), "redis", None)


def _terminal_redis_key(terminal_id: str, *, lock: bool = False) -> str:
    suffix = "lock" if lock else "lease"
    return f"{_TERMINAL_REDIS_PREFIX}:{suffix}:{terminal_id}"


def _terminal_lease_value(lease: str, state: str) -> str:
    return f"{state}:{lease}"


def _decode_redis_value(value) -> str | None:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value) if value is not None else None


def _cancel_terminal_expiry(key: tuple[int, str, str]) -> None:
    task = _terminal_expiry_tasks.pop(key, None)
    if task is not None and task is not asyncio.current_task():
        task.cancel()


@asynccontextmanager
async def _terminal_distributed_lock(
    redis,
    terminal_id: str,
) -> AsyncIterator[None]:
    """Serialize PTY lifecycle changes across WebUI worker processes."""

    if redis is None:
        yield
        return

    redis_key = _terminal_redis_key(terminal_id, lock=True)
    token = uuid.uuid4().hex
    deadline = asyncio.get_running_loop().time() + _TERMINAL_LOCK_WAIT_SECONDS
    while True:
        try:
            if await redis.set(redis_key, token, ex=_TERMINAL_LOCK_SECONDS, nx=True):
                break
        except (RedisConnectionError, RedisTimeoutError):
            # The SET may have succeeded even if its reply never arrived.
            try:
                if await redis.get(redis_key) in (token, token.encode()):
                    break
            except (RedisConnectionError, RedisTimeoutError) as error:
                raise HTTPException(503, "Workspace session storage is temporarily unavailable") from error
        if asyncio.get_running_loop().time() >= deadline:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="WangH terminal is busy; retry opening it",
            )
        await asyncio.sleep(0.05)

    try:
        yield
    finally:
        try:
            await redis.eval(
                _TERMINAL_COMPARE_DELETE_SCRIPT,
                1,
                redis_key,
                token,
            )
        except Exception:
            log.warning("Could not release WangH terminal lock", exc_info=True)


async def _issue_terminal_lease(
    redis,
    key: tuple[int, str, str],
    terminal_id: str,
    lease: str,
) -> None:
    if redis is None:
        previous = _terminal_leases.pop(key, None)
        if previous is not None:
            _terminal_attached.discard((key, previous))
        _terminal_leases[key] = lease
        return
    await redis.set(
        _terminal_redis_key(terminal_id),
        _terminal_lease_value(lease, "created"),
        ex=max(1, int(_TERMINAL_ATTACH_TIMEOUT_SECONDS) + 5),
    )


async def _terminal_lease_matches(
    redis,
    key: tuple[int, str, str],
    terminal_id: str,
    lease: str,
    *states: str,
) -> bool:
    if redis is None:
        if _terminal_leases.get(key) != lease:
            return False
        attached = (key, lease) in _terminal_attached
        return any((state == "attached") == attached for state in states)
    current = _decode_redis_value(await redis.get(_terminal_redis_key(terminal_id)))
    return current in {_terminal_lease_value(lease, state) for state in states}


async def _attach_terminal_lease(
    redis,
    key: tuple[int, str, str],
    terminal_id: str,
    lease: str,
) -> bool:
    if redis is None:
        if _terminal_leases.get(key) != lease or (key, lease) in _terminal_attached:
            return False
        _terminal_attached.add((key, lease))
        return True
    result = await redis.eval(
        _TERMINAL_ATTACH_SCRIPT,
        1,
        _terminal_redis_key(terminal_id),
        _terminal_lease_value(lease, "created"),
        _terminal_lease_value(lease, "attached"),
        str(_TERMINAL_ATTACHED_LEASE_SECONDS),
    )
    return bool(result)


async def _refresh_terminal_lease(
    redis,
    key: tuple[int, str, str],
    terminal_id: str,
    lease: str,
) -> bool:
    if redis is None:
        return (
            _terminal_leases.get(key) == lease
            and (
                key,
                lease,
            )
            in _terminal_attached
        )
    result = await redis.eval(
        _TERMINAL_REFRESH_SCRIPT,
        1,
        _terminal_redis_key(terminal_id),
        _terminal_lease_value(lease, "attached"),
        str(_TERMINAL_ATTACHED_LEASE_SECONDS),
    )
    return bool(result)


async def _release_terminal_lease(
    redis,
    key: tuple[int, str, str],
    terminal_id: str,
    lease: str,
    *states: str,
) -> bool:
    if redis is None:
        if not await _terminal_lease_matches(redis, key, terminal_id, lease, *states):
            return False
        _terminal_leases.pop(key, None)
        _terminal_attached.discard((key, lease))
        return True
    result = await redis.eval(
        _TERMINAL_COMPARE_DELETE_SCRIPT,
        1,
        _terminal_redis_key(terminal_id),
        *(_terminal_lease_value(lease, state) for state in states),
    )
    return bool(result)


def _terminal_target(target: DshProxyTarget) -> DshProxyTarget:
    if not target.base_url.rstrip("/").endswith("/agent"):
        raise RuntimeError("WangH terminal target has no Agent root")
    return DshProxyTarget(
        base_url=target.base_url.rstrip("/")[: -len("/agent")],
        headers=target.headers,
        connection=target.connection,
        policy_id=target.policy_id,
        context_id=target.context_id,
        direct=target.direct,
    )


def _terminal_auth_token(target: DshProxyTarget) -> str:
    authorization = str(target.headers.get("Authorization") or "")
    scheme, _, token = authorization.partition(" ")
    if scheme.casefold() != "bearer" or not token:
        raise RuntimeError("WangH terminal route has no bearer credential")
    return token


async def _terminal_http(
    target: DshProxyTarget,
    method: str,
    path: str,
    terminal_id: str,
    *,
    payload: dict | None = None,
    query: dict[str, str] | None = None,
    max_response_bytes: int | None = None,
    sandbox_mode: str | None = None,
    timeout_seconds: float = 15,
) -> tuple[int, bytes]:
    root = _terminal_target(target)
    headers = {**root.headers, "X-Session-Id": terminal_id, "Accept-Encoding": "identity"}
    if sandbox_mode is not None:
        headers["X-Wangh-Sandbox-Mode"] = sandbox_mode
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode(
            "utf-8"
        )
    session = await _get_proxy_session()
    async with session.request(
        method,
        _upstream_url(root, path, urlencode(query or {})),
        headers=headers,
        data=data,
        timeout=aiohttp.ClientTimeout(total=timeout_seconds),
        auto_decompress=True,
    ) as response:
        if max_response_bytes is None:
            return response.status, await response.read()
        try:
            body = await response.content.readexactly(max_response_bytes + 1)
        except asyncio.IncompleteReadError as error:
            body = error.partial
        if len(body) > max_response_bytes:
            return status.HTTP_413_CONTENT_TOO_LARGE, b""
        return response.status, body


def _terminal_failure(body: bytes, fallback: str) -> str:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return fallback
    if not isinstance(payload, dict):
        return fallback
    detail = payload.get("detail") or payload.get("error")
    return str(detail).strip() if detail else fallback


def _terminal_json_object(body: bytes) -> dict | None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


async def _terminal_is_reusable(
    target: DshProxyTarget,
    terminal_id: str,
    workspace_root: str,
    sandbox_mode: str = "workspace-write",
) -> bool:
    """Return whether an existing PTY is alive and rooted at ``workspace_root``.

    OpenTerminal deliberately keeps terminal metadata small and does not expose
    cwd on ``api/terminals/{id}``, so the cwd face is checked separately.  A
    missing/dead session is a normal cold-start result; malformed or unexpected
    responses are treated as non-reusable and the caller recreates it.
    """

    try:
        status_code, body = await _terminal_http(
            target, "GET", f"api/terminals/{terminal_id}", terminal_id
        )
        if status_code != 200:
            return False
        metadata = _terminal_json_object(body)
        if metadata is not None and metadata.get("sandbox_mode", "workspace-write") != sandbox_mode:
            raise HTTPException(
                status_code=409,
                detail="Close the existing terminal before opening it with different permissions",
            )
        cwd_status, cwd_body = await _terminal_http(
            target, "GET", "files/cwd", terminal_id
        )
        if cwd_status != 200:
            return False
        payload = _terminal_json_object(cwd_body)
        return payload is not None and payload.get("cwd") == workspace_root
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError):
        return False


@asynccontextmanager
async def _terminal_permission_lock(request, user, context: DshChatContext):
    terminal_id = "permissions:" + _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root
    )
    key = (id(asyncio.get_running_loop()), str(user.id), terminal_id)
    lock = _terminal_locks.setdefault(key, asyncio.Lock())
    async with lock, _terminal_distributed_lock(
        _terminal_coordination_redis(request), terminal_id
    ):
        yield


async def _terminal_sandbox_mode(request, user, context: DshChatContext) -> str:
    """Read the DSH permission projection without starting an agent turn."""
    native_draft_id = _draft_contexts.get((str(user.id), context.chat_id), {}).get(
        "native_harness_session_id"
    )
    if (
        not _session_value(context.session, "id")
        and native_draft_id != context.harness_session_id
    ):
        return _default_terminal_permission(user)
    target = await _resolve_target(
        request,
        user,
        context_id=context.terminal_context_id,
        affinity_key=context.harness_session_id,
        agent_session=context.session,
    )
    try:
        projections = await _target_rpc(
            target,
            "session.projections",
            {"sessionId": context.harness_session_id},
            rpc_id=f"terminal-policy-{uuid.uuid4().hex}",
        )
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
        raise HTTPException(status_code=503, detail="Conversation permissions are unavailable") from error
    values = projections.get("values") if isinstance(projections, dict) else None
    permissions = values.get("permissions") if isinstance(values, dict) else None
    mode = permissions.get("currentValue") if isinstance(permissions, dict) else None
    if not isinstance(mode, str) or mode not in {
        "read-only", "workspace-write", "danger-full-access"
    }:
        raise HTTPException(status_code=409, detail="Conversation permissions are unavailable")
    return mode


async def _apply_terminal_permission_change(
    request: Request, user, context: DshChatContext, envelope: dict
) -> Response:
    """Close only confirmed, owned browser terminals before the native change."""
    command = envelope.get("method") == "commands/execute"
    payload = envelope["payload"]
    if command:
        words = payload["args"]["line"].strip().split()
        requested = words[1] if len(words) >= 2 else ""
        confirmed = words[2:] == ["--close-terminals"]
        valid = len(words) == 2 or confirmed
    else:
        requested = payload.get("preset")
        confirmed = payload.get("closeTerminals", False)
        valid = isinstance(confirmed, bool)
    if not valid or requested not in ("read-only", "workspace-write", "danger-full-access"):
        return _rpc_error(
            envelope.get("rpcId"), code="bad-request", message="Invalid permission preset",
            details={"issues": []},
        )
    async with _terminal_permission_lock(request, user, context):
        redis = _terminal_coordination_redis(request)
        slots = [
            (
                _terminal_key(str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu),
                _terminal_session_id(str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu),
                gpu,
            )
            for gpu in (False, True)
            for slot in range(_TERMINAL_TAB_LIMIT)
        ]
        if redis is None:
            leases = [_terminal_leases.get(key) for key, _, _ in slots]
        else:
            values = await asyncio.gather(*(
                redis.get(_terminal_redis_key(terminal_id)) for _, terminal_id, _ in slots
            ))
            leases = [
                decoded.partition(":")[2] if (decoded := _decode_redis_value(value)) else None
                for value in values
            ]
        if any(leases):
            current = await _terminal_sandbox_mode(request, user, context)
            if requested != current:
                if not confirmed:
                    if command:
                        return _rpc_error(
                            envelope.get("rpcId"), code="command-error",
                            message="Confirm stopping this conversation's terminals before changing permissions",
                        )
                    return _rpc_ok(envelope.get("rpcId"), {"applied": False, "currentValue": current})
                active_run = await asyncio.to_thread(
                    _active_dsh_run_for_context, context, user, context.harness_session_id
                )
                if active_run is not None:
                    return _rpc_error(
                        envelope.get("rpcId"), code="agent-busy",
                        message="Stop the current response before changing permissions",
                        details={"reason": "response-running"},
                    )
                targets = {}
                for gpu in {gpu for (_, _, gpu), lease in zip(slots, leases) if lease}:
                    try:
                        targets[gpu] = await _resolve_terminal_target(
                            request, user, context_id=context.terminal_context_id,
                            **({"gpu": True, "existing_only": True} if gpu else {}),
                        )
                    except _WorkspaceExecutorIdle:
                        targets[gpu] = None

                async def close_owned_terminal(key, terminal_id, gpu, lease):
                    if not lease:
                        return
                    async with _terminal_distributed_lock(redis, terminal_id):
                        if await _terminal_lease_matches(redis, key, terminal_id, lease, "created", "attached"):
                            if targets[gpu] is not None:
                                await _delete_terminal(targets[gpu], terminal_id)
                            _cancel_terminal_expiry(key)
                            await _release_terminal_lease(redis, key, terminal_id, lease, "created", "attached")

                results = await asyncio.gather(*(
                    close_owned_terminal(key, terminal_id, gpu, lease)
                    for (key, terminal_id, gpu), lease in zip(slots, leases)
                ), return_exceptions=True)
                if any(isinstance(result, BaseException) for result in results):
                    return _rpc_error(
                        envelope.get("rpcId"), code="permission-change-failed",
                        message="Could not stop this conversation's terminals; permissions were not changed",
                    )
        target = await _resolve_target(
            request, user, context_id=context.terminal_context_id,
            affinity_key=context.harness_session_id, agent_session=context.session,
        )
        try:
            value = await _target_rpc(
                target, envelope["method"], payload, rpc_id=envelope["rpcId"]
            )
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
            log.info("Permission change unavailable for chat %s: %s", context.chat_id, error)
            return _rpc_error(
                envelope.get("rpcId"), code="permission-unavailable",
                message="Conversation permissions are unavailable",
            )
        return _rpc_ok(envelope.get("rpcId"), value)


def _workspace_rpc_path(context: DshChatContext, value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    path = os.path.normpath(
        raw if os.path.isabs(raw) else os.path.join(context.workspace_root, raw)
    )
    return path if _workspace_path_is_scoped(context, path) else None


_FOLDER_FILES_NAMESPACE = ".folder-files"


@dataclass(frozen=True)
class _WorkspaceResourcePath:
    scope: WorkspaceScope
    relative: str
    view_path: str
    # A root this chat ran in before; readable for history links, never written.
    history: bool = False

    @property
    def path(self) -> str:
        return self.scope.terminal_path(self.relative)


def _history_resource_path(user, roots, candidate):
    """Authorize one path under a root this conversation ran in before."""
    for root in sorted(dict.fromkeys(roots), key=len, reverse=True):
        if root == AGENT_WORKSPACE_ROOT or not (candidate == root or candidate.startswith(f"{root}/")):
            continue
        relative = os.path.relpath(candidate, root)
        if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in relative.split("/")):
            return None
        # History is addressed by its absolute path; there is no virtual
        # directory for it in the folder's Files view.
        return _WorkspaceResourcePath(WorkspaceScope(str(getattr(user, "id", "")), None, None, root),
            relative, candidate, history=True)
    return None


def _folder_resource_path(context, user, scope, value, *, list_root=False):
    """Separate shared Files addresses from immutable native execution paths."""
    if not isinstance(value, str) or not value.strip() or "\x00" in value or "\\" in value:
        return None
    raw = value
    workspace_relative = os.path.normpath(raw)
    if not os.path.isabs(workspace_relative) and any(
        workspace_relative.startswith(f"{prefix}/")
        for prefix in (AGENT_CONVERSATION_WORKSPACE_DIRECTORY, AGENT_GENERAL_WORKSPACE_DIRECTORY,
                       AGENT_WORKSPACE_PROJECTS_DIRECTORY, ".folders")
    ):
        # Model links may be relative to the Executor root rather than the Session cwd.
        # The ordinary scope checks below still authorize the resolved address.
        raw = os.path.join(AGENT_WORKSPACE_ROOT, workspace_relative)
    execution_root = os.path.normpath(context.workspace_root)
    state = _session_value(getattr(context, "session", None), "context_state", {}) or {}
    moves = scope.moves if scope is not None else workspace_move_entries(state)
    # Files moved out of a chat dir keep working under their old address.
    moved = translate_moved_path(os.path.normpath(raw), moves)
    private_selection = (
        scope is None and state.get("workspace_folder_selected") is True
        and _stored_workspace_folder_id(context) is None
    )
    if private_selection:
        native_root = execution_root
        execution_root = conversation_execution_root(None, str(user.id), context.chat_id, state)
        # DSH's browser root remains the immutable native cwd. Its Files
        # root/virtual addresses are aliases for the selected private cwd.
        virtual = f"{native_root}/{_FOLDER_FILES_NAMESPACE}"
        candidate = os.path.normpath(raw)
        if moved is not None:
            raw = moved[0]
        elif list_root and candidate == native_root:
            raw = execution_root
        elif candidate == virtual or candidate.startswith(f"{virtual}/"):
            raw = os.path.join(execution_root, os.path.relpath(candidate, virtual))
        elif (native_root.startswith(f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}/")
                and (candidate == native_root or candidate.startswith(f"{native_root}/"))):
            # Absolute links retained in forked history address the child's
            # copied bytes, even after the parent conversation is removed.
            raw = os.path.join(execution_root, os.path.relpath(candidate, native_root))
            moved = translate_moved_path(raw, moves)
            raw = moved[0] if moved is not None else raw
        context = replace(context, executor_root=execution_root)
    elif scope is not None:
        native = execution_root
        candidate = os.path.normpath(raw)
        virtual = f"{native}/{_FOLDER_FILES_NAMESPACE}"
        legacy = f"{virtual}/.conversation-files/"
        if list_root and candidate == native:
            # The Files root follows the selected folder. Apply this before
            # translating fork history to the now-vacated private directory.
            raw = scope.root
        elif moved is not None:
            raw = moved[0]
        elif (absolute := os.path.normpath(os.path.join(native, candidate))).startswith(legacy):
            # Before 0.9 a folder listed member chat dirs read-only under
            # .conversation-files/<chat id>; released history keeps those links.
            chat_id, _, rest = absolute[len(legacy):].partition("/")
            try:
                moved = translate_moved_path(os.path.normpath(os.path.join(
                    conversation_workspace_path(None, str(user.id), chat_id), rest)), moves)
            except ValueError:
                moved = None
            if moved is None:
                return None
            raw = moved[0]
        elif (state.get("workspace_private_root")
                and native.startswith(f"{AGENT_WORKSPACE_ROOT}/{AGENT_CONVERSATION_WORKSPACE_DIRECTORY}/")
                and not (candidate == virtual or candidate.startswith(f"{virtual}/"))
                and (candidate == native or candidate.startswith(f"{native}/"))):
            # A branch moved into a folder copied its parent's files to its own dir.
            raw = os.path.join(state["workspace_private_root"], os.path.relpath(candidate, native))
            moved = translate_moved_path(raw, moves)
            raw = moved[0] if moved is not None else raw
    candidate = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(execution_root, raw))
    virtual_root = f"{execution_root}/{_FOLDER_FILES_NAMESPACE}"
    is_virtual = candidate == virtual_root or candidate.startswith(f"{virtual_root}/")
    # A chat outside any folder reads only its own directory, plus a file that
    # moved out of it (rule 3 after rule 1); folder chats keep earlier roots.
    history_roots = (*(scope.history_roots if scope is not None else ()),
        *((moved[1],) if moved is not None else ()))
    if scope is None:
        if is_virtual:
            return None
        if _workspace_path_is_scoped(context, candidate):
            relative = os.path.relpath(candidate, execution_root)
            return _WorkspaceResourcePath(WorkspaceScope(str(getattr(user, "id", "")),
                _session_value(getattr(context, "session", None), "project_id"), None, execution_root),
                relative, f"{_FOLDER_FILES_NAMESPACE}/{relative}" if private_selection else relative)
        return _history_resource_path(user, history_roots, candidate)
    if is_virtual or (list_root and candidate == execution_root):
        relative = os.path.relpath(candidate, virtual_root) if is_virtual else "."
        return _WorkspaceResourcePath(scope, relative,
            _FOLDER_FILES_NAMESPACE if relative == "." else f"{_FOLDER_FILES_NAMESPACE}/{relative}")
    if candidate == scope.root or candidate.startswith(f"{scope.root}/"):
        relative = os.path.relpath(candidate, scope.root)
        return _WorkspaceResourcePath(scope, relative,
            _FOLDER_FILES_NAMESPACE if relative == "." else f"{_FOLDER_FILES_NAMESPACE}/{relative}")
    return _history_resource_path(user, history_roots, candidate)


async def _current_draft_workspace_context(user, context):
    """Refresh folder metadata retained by a blank draft's native Remote."""
    if not (_is_dsh_draft_id(getattr(context, "chat_id", ""))
        and _session_value(getattr(context, "session", None), "chat_id") in (None, "")):
        return context
    current = None
    if (str(user.id), context.chat_id) in _draft_contexts:
        current = _ephemeral_draft_context(user, context.chat_id, None)
    elif _session_value(context.session, "id"):
        session = await asyncio.to_thread(Agents.get_draft_session_by_route_id, context.chat_id, str(user.id))
        folder_id = None
        if session is None:
            # The same Remote may outlive first-prompt materialization. Reuse
            # scalar location metadata, never load the transcript to refresh.
            session = await asyncio.to_thread(Agents.get_session_by_chat, context.chat_id, str(user.id))
            if session is not None:
                folder_id = await asyncio.to_thread(Chats.get_chat_folder_id, context.chat_id, str(user.id))
        if session is not None:
            state = _session_value(session, "context_state", {}) or {}
            chat = {"id": context.chat_id, "user_id": str(user.id),
                "folder_id": folder_id if _session_value(session, "chat_id") else state.get("workspace_folder_id"),
                "chat": _chat_value(context.chat, "chat", {})}
            current = replace(context, chat=chat, session=session, executor_root=None)
    if current is None:
        return context
    if (current.harness_session_id != context.harness_session_id
        or current.workspace_root != replace(context, executor_root=None).workspace_root):
        raise HTTPException(409, "Workspace changed in another browser session")
    return current


async def _current_folder_file_scope(user, context):
    state = _session_value(getattr(context, "session", None), "context_state", {})
    draft_folder_id = (state.get("workspace_folder_id") if isinstance(state, dict)
        and _is_dsh_draft_id(context.chat_id)
        and _session_value(getattr(context, "session", None), "chat_id") in (None, "") else None)
    return await asyncio.to_thread(shared_folder_workspace_scope, user, context.chat_id, draft_folder_id=draft_folder_id)


async def _resolved_folder_resource_path(request, context, user, scope, value, *, list_root=False):
    resource = _folder_resource_path(context, user, scope, value, list_root=list_root)
    if resource is None:
        return resource
    if scope is None:
        if resource.scope.root != context.workspace_root and not resource.history:
            await _prepare_execution_workspace(request, user, context)
        return resource
    execution_root = await _prepare_execution_workspace(request, user, context, scope=scope)
    if execution_root != scope.root and resource.scope.root == scope.root:
        raise HTTPException(503, "Folder files are temporarily unavailable. Please try again.")
    if resource.scope.root == scope.root:
        return resource
    from open_webui.routers.agent_files import resolve_imported_workspace_path

    path = await resolve_imported_workspace_path(request, user, scope, resource.path)
    if path == resource.path:
        return resource
    relative = scope.relative_path(path)
    return _WorkspaceResourcePath(scope, relative, _FOLDER_FILES_NAMESPACE if relative == "."
        else f"{_FOLDER_FILES_NAMESPACE}/{relative}")


async def _scope_workspace_watch_frame(user, context, frame):
    """Translate an authorized original reference into the same virtual reader."""
    payload = frame.get("payload")
    args = payload.get("args") if isinstance(payload, dict) else None
    if not isinstance(args, dict):
        return None
    context = await _current_draft_workspace_context(user, context)
    scope = await _current_folder_file_scope(user, context)
    resource = _folder_resource_path(context, user, scope, args.get("path"), list_root=True)
    if resource is None or resource.history:
        return None
    return {**frame, "payload": {**payload, "args": {**args,
        "path": os.path.join(context.workspace_root, resource.view_path)}}}


def _workspace_directory_crumbs(
    context: DshChatContext, path: str
) -> list[dict[str, object]]:
    root = os.path.normpath(context.workspace_root)
    crumbs: list[dict[str, object]] = [
        {
            "name": os.path.basename(root) or root,
            "path": root,
            "hidden": False,
            "kind": "directory",
        }
    ]
    relative = os.path.relpath(path, root)
    if relative == ".":
        return crumbs
    current = root
    for part in relative.split(os.sep):
        current = os.path.join(current, part)
        crumbs.append(
            {
                "name": part,
                "path": current,
                "hidden": False,
                "kind": "directory",
            }
        )
    return crumbs


def _workspace_name_is_safe(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and value not in {".", ".."}
        and "/" not in value
        and "\\" not in value
        and "\x00" not in value
    )


def _workspace_directory_entries(
    context: DshChatContext,
    parent: str,
    entries: list,
) -> tuple[list[dict[str, object]], bool]:
    projected: list[dict[str, object]] = []
    truncated = False
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        kind = item.get("type")
        if not _workspace_name_is_safe(name) or kind not in {"directory", "file"}:
            continue
        if name in PRIVATE_WORKSPACE_DIRECTORIES:
            continue
        child = os.path.normpath(os.path.join(parent, name))
        if not _workspace_path_is_scoped(context, child):
            continue
        if len(projected) == _WORKSPACE_DIRECTORY_MAX_ENTRIES:
            truncated = True
            break
        row: dict[str, object] = {
            "name": name,
            "path": child,
            "hidden": name.startswith("."),
            "kind": kind,
        }
        size = item.get("size")
        if kind == "file" and isinstance(size, int) and not isinstance(size, bool):
            row["size"] = max(0, size)
        modified = item.get("modified")
        if isinstance(modified, (int, float)) and not isinstance(modified, bool) and math.isfinite(modified) and modified >= 0:
            row["modified"] = modified
        projected.append(row)
    return projected, truncated


def _workspace_media_type(path: str) -> str:
    media_type, _encoding = mimetypes.guess_type(path)
    return media_type or "application/octet-stream"


def _workspace_media_type_is_text(media_type: str) -> bool:
    return media_type.startswith("text/") or media_type in {
        "application/json",
        "application/javascript",
        "application/sql",
        "application/toml",
        "application/xml",
        "application/yaml",
    }


def _workspace_file_error(
    rpc_id: object,
    context: DshChatContext,
    path: str,
    *,
    code: str,
    message: str,
    size: int | None = None,
) -> Response:
    details: dict[str, object] = {
        "sessionId": context.harness_session_id,
        "path": path,
    }
    if code == "file-too-large":
        details.update(
            {
                "size": size or _WORKSPACE_FILE_MAX_BYTES + 1,
                "maxBytes": _WORKSPACE_FILE_MAX_BYTES,
            }
        )
    return _rpc_error(rpc_id, code=code, message=message, details=details)


_workspace_listing_cache = WorkspaceListingCache()


def _invalidate_workspace_listing(user, context):
    _workspace_listing_cache.invalidate(_terminal_session_id(str(user.id), context.chat_id, context.workspace_root))


async def _terminal_workspace_listing(target, terminal_id, context, path, *, polling=False):
    key = (terminal_id, str(target.base_url), str(target.context_id), context.workspace_root, path, polling)
    return await _workspace_listing_cache.read(key,
        lambda: _uncached_terminal_workspace_listing(target, terminal_id, context, path, polling=polling))


async def _uncached_terminal_workspace_listing(
    target: DshProxyTarget,
    terminal_id: str,
    context: DshChatContext,
    path: str,
    *,
    polling: bool = False,
) -> tuple[int, bytes]:
    status_code, body = await _terminal_http(
        target,
        "GET",
        "files/list",
        terminal_id,
        query={"directory": path},
    )
    if polling or status_code != status.HTTP_404_NOT_FOUND or os.path.normpath(
        path
    ) != os.path.normpath(context.workspace_root):
        return status_code, body
    mkdir_status, mkdir_body = await _terminal_http(
        target,
        "POST",
        "files/mkdir",
        terminal_id,
        payload={"path": context.workspace_root},
    )
    if mkdir_status >= 400:
        return mkdir_status, mkdir_body
    return await _terminal_http(
        target,
        "GET",
        "files/list",
        terminal_id,
        query={"directory": path},
    )


def _forget_passive_workspace_route(target, user):
    invalidate_agent_runtime_route(target.connection, user_id=user.id,
        policy_id=target.policy_id, context_id=target.context_id)


async def _executor_workspace_read_with_route_retry(
    request: Request,
    user,
    context: DshChatContext,
    target: DshProxyTarget,
    operation,
    *,
    polling: bool = False,
) -> tuple[DshProxyTarget, int, bytes]:
    """Refresh one stale direct executor route and replay one read operation."""

    try:
        status_code, body = await operation(target)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        if polling:
            _forget_passive_workspace_route(target, user)
            raise _WorkspaceExecutorIdle() from None
        if not target.direct:
            raise
    else:
        if not target.direct or status_code not in {
            status.HTTP_401_UNAUTHORIZED,
            status.HTTP_403_FORBIDDEN,
        }:
            return target, status_code, body

    if polling:
        _forget_passive_workspace_route(target, user)
        raise _WorkspaceExecutorIdle()

    refreshed_target = await _refresh_workspace_read_route(request, user, context, target)
    status_code, body = await operation(refreshed_target)
    return refreshed_target, status_code, body


async def _refresh_workspace_read_route(request, user, context, target):
    """Forget the old executor address and credentials before replaying a read."""
    invalidate_agent_runtime_route(
        target.connection,
        user_id=user.id,
        policy_id=target.policy_id,
        context_id=target.context_id,
    )
    try:
        parsed_target = urlsplit(target.base_url)
        route_host = parsed_target.hostname
        route_port = parsed_target.port or (
            443 if parsed_target.scheme == "https" else 80
        )
    except ValueError:
        route_host = None
        route_port = None
    if route_host is not None and route_port is not None:
        for proxy_session in _proxy_sessions.values():
            connector = getattr(proxy_session, "connector", None)
            clear_dns_cache = getattr(connector, "clear_dns_cache", None)
            if callable(clear_dns_cache) and not getattr(connector, "closed", False):
                clear_dns_cache(host=route_host, port=route_port)
    return await _resolve_terminal_target(
        request,
        user,
        context_id=context.terminal_context_id,
        force_refresh=True,
    )


async def _open_scoped_workspace_download(request, user, context, path, *, method="GET", byte_range=None, if_range=None, max_bytes=None, preview=False, workspace_root=None, polling=False, office_editor=False):
    """Open the Executor's existing no-follow, workspace-confined byte stream."""
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id,
        **({"polling": True} if polling else {}))
    session = await _get_proxy_session()
    terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)

    async def open_file(current):
        root = _terminal_target(current)
        return await session.request(method, _upstream_url(root, "files/download", urlencode({
            "path": path, "root": workspace_root or context.workspace_root,
            **({"max_bytes": max_bytes} if max_bytes is not None else {}),
            **({"preview": "true"} if preview else {}),
            **({"office_editor": "true"} if office_editor else {}),
        })), headers={**root.headers, "X-Session-Id": terminal_id,
            **({"Range": byte_range} if byte_range is not None else {}),
            **({"If-Range": if_range} if if_range is not None else {})},
            # Conversion can queue for 10 seconds before its 60-second process deadline.
            timeout=aiohttp.ClientTimeout(total=None, connect=15, sock_read=90 if preview else 60), allow_redirects=False)

    try:
        upstream = await open_file(target)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        if polling:
            _forget_passive_workspace_route(target, user)
            raise _WorkspaceExecutorIdle() from None
        if not target.direct or preview:
            raise
    else:
        if not target.direct or upstream.status not in {401, 403}:
            return upstream
        upstream.release()
        if polling:
            _forget_passive_workspace_route(target, user)
            raise _WorkspaceExecutorIdle()
    target = await _refresh_workspace_read_route(request, user, context, target)
    return await open_file(target)


async def _scoped_workspace_media(request, user, context):
    if ENABLE_LIBRARY and request.method == "GET":
        project_id = ((_chat_value(context.chat, "meta", {}) or {}).get("library") or {}).get("project_id")
        if project_id:
            from open_webui.routers.library_writing import FIGURE_HEADERS, writing_figure_redirect

            if Path(request.query_params.get("path", "")).suffix.lower() in FIGURE_HEADERS:
                return await asyncio.to_thread(writing_figure_redirect, request, user, project_id, context.workspace_root)
    context = await _current_draft_workspace_context(user, context)
    scope = await _current_folder_file_scope(user, context)
    resource = await _resolved_folder_resource_path(request, context, user, scope, request.query_params.get("path"))
    if resource is None:
        raise HTTPException(403, "File path is outside this workspace")
    path = resource.path
    upstream = await _open_scoped_workspace_download(request, user, context, path,
        method=request.method, byte_range=request.headers.get("range"), max_bytes=MAX_UPLOAD_BYTES,
        workspace_root=resource.scope.root)
    if upstream.status not in {200, 206, 416}:
        code = upstream.status
        upstream.release()
        raise HTTPException(code if code in {400, 403, 404, 413} else 502, "File could not be read")
    response = _WorkspaceDownloadResponse(upstream, os.path.basename(path))
    response.headers["content-disposition"] = "inline"
    response.headers["content-type"] = _workspace_media_type(path)
    response.headers["content-security-policy"] = "sandbox; default-src 'none'"
    return response


async def _proxy_office_resource(request, user, context, envelope):
    """Use the account-scoped Executor converter behind the native preview contract."""
    context = await _current_draft_workspace_context(user, context)
    rpc_id, payload = envelope["rpcId"], envelope["payload"]
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
    # This opaque identity invalidates cached previews when the execution route changes.
    generation = hashlib.sha256(("executor-office-v1\0" + str(target.base_url)
        + "\0" + str(target.context_id)).encode()).hexdigest()
    if envelope["method"] == "officeToPdf.generation":
        return _rpc_ok(rpc_id, generation)
    scope = await _current_folder_file_scope(user, context)
    resource = await _resolved_folder_resource_path(request, context, user, scope, payload.get("path"))
    if resource is None or payload.get("priority") not in {"foreground", "background"}:
        return _rpc_error(rpc_id, code="gateway/bad-request", message="Invalid document preview request")
    path = resource.path
    download_scope = {"workspace_root": resource.scope.root}
    source = converted = check = None
    try:
        source = await _open_scoped_workspace_download(request, user, context, path,
            method="HEAD", max_bytes=MAX_UPLOAD_BYTES, **download_scope)
        if source.status != 200:
            reason = {404: "not-found", 403: "not-regular-file", 413: "too-large"}.get(source.status)
            if reason:
                return _rpc_error(rpc_id, code=f"workspace-file/{reason}",
                    message="Document could not be read", details={"path": path,
                        **({"limit": MAX_UPLOAD_BYTES} if reason == "too-large" else {}),
                        **({"kind": "other"} if reason == "not-regular-file" else {})})
            raise HTTPException(502, "Document could not be read")
        metadata = file_metadata(path, source.headers)
        source.release()
        source = None
        converted = await _open_scoped_workspace_download(request, user, context, path,
            max_bytes=MAX_UPLOAD_BYTES, preview=True, **download_scope)
        if converted.status != 200:
            reason = {413: "input-too-large", 422: "invalid-document", 429: "busy",
                503: "unavailable", 504: "timeout", 409: "source-changed"}.get(converted.status, "failed")
            return _rpc_error(rpc_id, code="document-render/failed", message="Document preview failed",
                details={"reason": reason})
        check = await _open_scoped_workspace_download(request, user, context, path, method="HEAD", **download_scope)
        if check.status != 200 or file_metadata(path, check.headers) != metadata:
            return _rpc_error(rpc_id, code="document-render/failed", message="Document changed; reopen its preview",
                details={"reason": "source-changed"})
        response = binary_response(rpc_id, {**metadata, "offset": 0, "eof": True,
            "generation": generation, "missingFonts": []}, converted)
        converted = None
        return response
    except (asyncio.TimeoutError, aiohttp.ClientError) as error:
        return _rpc_error(rpc_id, code="document-render/failed", message="Document preview failed",
            details={"reason": "timeout" if isinstance(error, asyncio.TimeoutError) else "unavailable"})
    finally:
        for upstream in (source, converted, check):
            if upstream is not None:
                upstream.release()


async def _proxy_executor_file_references(request, user, context, envelope):
    """Adapt Executor filename discovery to DSH's path-only mention contract."""
    context = await _current_draft_workspace_context(user, context)
    rpc_id = envelope["rpcId"]
    query = envelope["payload"]["args"].get("query")
    if not isinstance(query, str) or len(query) > 4096 or "\x00" in query:
        return _rpc_error(rpc_id, code="bad-request", message="Invalid file reference query")
    state = _session_value(context.session, "context_state", {}) or {}
    if state.get("workspace_folder_selected") is True and _stored_workspace_folder_id(context) is None:
        execution_root = await _prepare_execution_workspace(request, user, context)
        context = replace(context, executor_root=execution_root)
    query = query.replace("\\", "/")
    directory, separator, fragment = query.rpartition("/")
    list_directory = not query or bool(separator)

    async def discover():
        scope = await _current_folder_file_scope(user, context)
        if scope is not None:
            return await _shared_folder_file_references(request, user, context, envelope,
                scope, query, directory, fragment, list_directory, bool(separator))
        path = _workspace_rpc_path(context, (directory or "/") if separator else context.workspace_root)
        if path is None:
            return _rpc_ok(rpc_id, [])
        target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
        terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
        _, code, body = await _executor_workspace_read_with_route_retry(
            request, user, context, target,
            lambda current: _terminal_workspace_listing(current, terminal_id, context, path)
            if list_directory else _terminal_http(
                current, "GET", "files/search", terminal_id,
                query={"path": context.workspace_root, "query": query,
                       "limit": str(_FILE_REFERENCE_MAX_RESULTS), "type": "any",
                       "show_hidden": "true" if query.startswith(".") else "false"},
                max_response_bytes=1024 * 1024,
            ),
        )
        if code == 404:
            return _rpc_ok(rpc_id, [])
        if code >= 400:
            return _rpc_error(rpc_id, code="directory-unreadable", message="Workspace references are unavailable")
        listing = _terminal_json_object(body)
        entries = listing.get("entries" if list_directory else "results") if listing else None
        if not isinstance(entries, list):
            return _rpc_error(rpc_id, code="internal", message="Invalid workspace reference results")
        if list_directory:
            entries, _ = _workspace_directory_entries(context, path, entries)
            entries.sort(key=lambda item: (item["kind"] != "directory", item["name"].lower(), item["name"]))
        candidates = []
        seen = set()
        for item in entries:
            if not isinstance(item, dict):
                continue
            kind = item.get("kind" if list_directory else "type")
            candidate = _workspace_rpc_path(context, item.get("path"))
            if kind not in {"file", "directory"} or candidate is None:
                continue
            relative = os.path.relpath(candidate, context.workspace_root).replace("\\", "/")
            parts = relative.split("/")
            if relative == "." or ".wangh-runtime" in parts:
                continue
            if not (query.startswith(".") or "/." in query) and any(part.startswith(".") for part in parts):
                continue
            if list_directory and fragment.casefold() not in os.path.basename(candidate).casefold():
                continue
            if candidate in seen:
                continue
            seen.add(candidate)
            candidates.append({"path": candidate if query.startswith("/") else relative, "kind": kind})
            if len(candidates) == _FILE_REFERENCE_MAX_RESULTS:
                break
        return _rpc_ok(rpc_id, candidates)

    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    discovery = asyncio.create_task(discover())
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        done, _ = await asyncio.wait({discovery, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            return Response(status_code=499)
        return await discovery
    except (aiohttp.ClientError, asyncio.TimeoutError, HTTPException):
        return _rpc_error(rpc_id, code="directory-unreadable", message="Workspace references are unavailable")
    finally:
        discovery.cancel()
        disconnected.cancel()
        await asyncio.gather(discovery, disconnected, return_exceptions=True)


async def _shared_folder_file_references(request, user, context, envelope, scope,
    query, directory, fragment, list_directory, has_separator):
    """Discover files in the folder's shared root."""
    entries = []
    if list_directory:
        resource = await _resolved_folder_resource_path(request, context, user, scope,
            directory if has_separator and directory else context.workspace_root, list_root=True)
        if resource is None or resource.scope.root != scope.root:
            return _rpc_ok(envelope["rpcId"], [])
        relative = resource.view_path[len(_FOLDER_FILES_NAMESPACE):].lstrip("/") or "."
        listing = await list_workspace_directory(request, user, relative, scope)
        entries = [{"path": entry["absolute_path"], "kind": "directory" if entry["type"] == "directory" else "file"}
            for entry in listing["entries"]
            if not has_separator or fragment.casefold() in entry["name"].casefold()]
    else:
        resource = await _resolved_folder_resource_path(request, context, user, scope, scope.root, list_root=True)
        if resource is None:
            return _rpc_ok(envelope["rpcId"], [])
        target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
        terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
        limit = asyncio.Semaphore(8)
        roots = [scope.root]

        async def search(root):
            async with limit:
                _, code, body = await _executor_workspace_read_with_route_retry(
                    request, user, context, target,
                    lambda current: _terminal_http(current, "GET", "files/search", terminal_id,
                        query={"path": root, "query": query, "limit": str(_FILE_REFERENCE_MAX_RESULTS),
                            "type": "any", "show_hidden": "true" if query.startswith(".") else "false"},
                        max_response_bytes=1024 * 1024))
                if code == 404:
                    return []
                if code >= 400:
                    raise HTTPException(502, "Workspace references are unavailable")
                listing = _terminal_json_object(body)
                values = listing.get("results") if listing else None
                if not isinstance(values, list):
                    raise HTTPException(502, "Invalid workspace reference results")
                return [{"path": value.get("path"), "kind": value.get("type")}
                    for value in values if isinstance(value, dict)]

        entries = [item for result in await asyncio.gather(*(search(root) for root in roots)) for item in result]
    candidates = []
    seen = set()
    native_root = os.path.normpath(replace(context, executor_root=None).workspace_root)
    for entry in entries:
        resource = _folder_resource_path(context, user, scope, entry.get("path"))
        if (resource is None or entry.get("kind") not in {"file", "directory"}
                or resource.scope.root != scope.root):
            continue
        if any(part in PRIVATE_WORKSPACE_DIRECTORIES
                for part in resource.relative.split("/")):
            continue
        if resource.path in seen or resource.relative == ".":
            continue
        seen.add(resource.path)
        # Shared folder files are offered relative to the folder, like files in
        # a standalone chat, when the native cwd is that folder; the model and
        # the DSH preview then resolve the same address. Other addresses stay
        # absolute because only that form resolves for both.
        shown = (resource.relative if native_root == scope.root
            and not query.startswith("/") else resource.path)
        # The label names the file the way Files does; `path` stays the
        # resolvable mention text the model reads.
        label = resource.relative
        candidates.append({"path": shown, "kind": entry["kind"],
            **({"label": label} if label != shown else {})})
        if len(candidates) == _FILE_REFERENCE_MAX_RESULTS:
            break
    return _rpc_ok(envelope["rpcId"], candidates)


async def _proxy_workspace_resource(request, user, context, envelope, *, polling=False):
    """Adapt the native DSH resource reader to this account's Executor."""
    context = await _current_draft_workspace_context(user, context)
    rpc_id, payload = envelope["rpcId"], envelope["payload"]
    method = envelope["method"].rsplit(".", 1)[-1]
    raw_path = payload.get("path")
    scope = await _current_folder_file_scope(user, context)
    if method == "search":
        search = payload.get("request")
        if (not isinstance(search, dict)
            or set(search) != {"query", "excludedPaths", "includeHidden", "respectGitignore"}
            or not isinstance(search["query"], str) or not search["query"].strip()
            or not isinstance(search["excludedPaths"], list)
            or any(not isinstance(value, str) for value in search["excludedPaths"])
            or type(search["includeHidden"]) is not bool or type(search["respectGitignore"]) is not bool):
            return _rpc_error(rpc_id, code="gateway/bad-request", message="Invalid workspace search")
    options = payload.get("options", {})
    if not isinstance(options, dict) or set(options) - {"range", "baseFile"}:
        return _rpc_error(rpc_id, code="gateway/bad-request", message="Invalid byte read options")
    base = options.get("baseFile")
    if base is not None:
        base_resource = await _resolved_folder_resource_path(request, context, user, scope, base)
        if base_resource is None or not isinstance(raw_path, str) or os.path.isabs(raw_path):
            return _rpc_error(rpc_id, code="workspace-file/outside-workspace", message="Invalid base file", details={"path": raw_path})
        raw_path = os.path.join(os.path.dirname(base_resource.path), raw_path)
    requested_path = raw_path or (context.workspace_root if method in {"list", "search"} else None)
    resource = (_folder_resource_path(context, user, scope, requested_path, list_root=method == "list")
        if polling else await _resolved_folder_resource_path(request, context, user, scope,
            requested_path, list_root=method in {"list", "search"}))
    if resource is None:
        return _rpc_error(rpc_id, code="workspace-file/outside-workspace", message="File path is outside this workspace", details={"path": raw_path})
    path = resource.path
    upstream = None
    try:
        if method == "search":
            from open_webui.routers.chats import _await_search_request

            target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
            terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
            _, code, body = await _await_search_request(request,
                _executor_workspace_read_with_route_retry(request, user, context, target,
                    lambda current: _terminal_http(current, "GET", "files/search", terminal_id,
                        query={"path": path, "query": search["query"].strip(), "workspace": "true",
                            "excluded_paths": json.dumps([*search["excludedPaths"], *sorted(PRIVATE_WORKSPACE_DIRECTORIES)]),
                            "show_hidden": str(search["includeHidden"]).lower(),
                            "respect_gitignore": str(search["respectGitignore"]).lower()},
                        max_response_bytes=1024 * 1024, timeout_seconds=35)))
            if code >= 400:
                return _rpc_error(rpc_id, code="workspace-file/not-found" if code == 404 else "workspace-file/search-failed",
                    message=_terminal_failure(body, "Workspace search failed"), details={"path": path} if code == 404 else {})
            result = _terminal_json_object(body)
            if (result is None or not isinstance(result.get("matches"), list)
                or type(result.get("truncated")) is not bool or type(result.get("incomplete")) is not bool):
                raise HTTPException(502, "Invalid workspace search results")
            matches = []
            for item in result["matches"]:
                if not isinstance(item, dict) or item.get("type") not in {"file", "directory", "other"}:
                    raise HTTPException(502, "Invalid workspace search match")
                if not workspace_path_allowed(path, item.get("path")):
                    continue
                found = _folder_resource_path(context, user, scope, os.path.join(path, item["path"]))
                if (found is None or found.scope.root != resource.scope.root
                    or found.relative == "."
                    or any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in found.relative.split("/"))):
                    continue
                matches.append({"path": found.view_path, "type": item["type"]})
            return _rpc_ok(rpc_id, {**result, "matches": matches})
        if method == "list":
            if not polling and scope is not None and resource.scope.root == scope.root:
                relative = resource.view_path[len(_FOLDER_FILES_NAMESPACE):].lstrip("/") or "."
                listing = await list_workspace_directory(request, user, relative, scope)
                entries = [{**child,
                    "type": "file" if child["type"] == "workspace_file" else child["type"],
                    "path": f"{_FOLDER_FILES_NAMESPACE}/{child['path']}"}
                    for child in listing["entries"]]
                return _rpc_ok(rpc_id, {"path": "" if relative == "." else resource.view_path,
                    "entries": entries[:_WORKSPACE_DIRECTORY_MAX_ENTRIES],
                    "truncated": len(entries) > _WORKSPACE_DIRECTORY_MAX_ENTRIES})
            file_context = replace(context, executor_root=resource.scope.root)
            previous = await _proxy_executor_host_rpc(request, user, file_context, {
                **envelope, "method": "host.listDirectory", "payload": {"path": path}},
                **({"polling": True} if polling else {}))
            result = json.loads(previous.body)["result"]
            if not result["ok"]:
                return previous
            listing = result["value"]
            entries = [{"name": child["name"], "type": child["kind"],
                **({"size": child["size"]} if child.get("size") is not None else {}),
                **({"modified": child["modified"]} if child.get("modified") is not None else {})}
                for child in listing["entries"]]
            if any(entry["type"] == "file" for entry in entries):
                stored = await asyncio.to_thread(_stored_file_sources, str(user.id), resource.scope.root)
                for entry in entries:
                    relative = os.path.relpath(os.path.join(path, entry["name"]), resource.scope.root).replace("\\", "/")
                    source = stored.get(relative) if entry["type"] == "file" else None
                    if source is not None and source["created_at"] is not None:
                        entry["uploaded_at"] = source["created_at"]
            private_selection = (resource.scope.root != context.workspace_root
                or (polling and scope is not None and resource.scope.root == scope.root))
            if private_selection:
                for entry in entries:
                    entry["path"] = os.path.normpath(f"{resource.view_path}/{entry['name']}")
                    entry["absolute_path"] = os.path.join(path, entry["name"])
            entries.sort(key=lambda child: child["name"])
            return _rpc_ok(rpc_id, {"path": "" if path == resource.scope.root else
                (resource.view_path if private_selection else os.path.relpath(path, resource.scope.root).replace("\\", "/")),
                "entries": entries, "truncated": listing["truncated"]})
        byte_range = None
        offset = 0
        if method == "read":
            window = payload.get("range")
            if not isinstance(window, dict) or set(window) - {"offset", "limit"}:
                raise ValueError("Invalid text page")
            offset = bounded_integer(window.get("offset"), 1, 1, 2**53 - 1)
            limit = bounded_integer(window.get("limit"), MAX_LINES, 1, MAX_LINES)
        elif method == "readBytes" and "range" in options:
            window = options["range"]
            if not isinstance(window, dict) or set(window) - {"offset", "length"}:
                raise ValueError("Invalid byte window")
            offset = bounded_integer(window.get("offset"), 0, 0, 2**53 - 1)
            length = bounded_integer(window.get("length"), MAX_PAGE_BYTES, 1, MAX_PAGE_BYTES)
            byte_range = f"bytes={offset}-{offset + length - 1}"
        upstream = await _open_scoped_workspace_download(request, user, context, path,
            method="HEAD" if method == "stat" else "GET", byte_range=byte_range,
            max_bytes=MAX_UPLOAD_BYTES if method == "readBytes" and byte_range is None else None,
            workspace_root=resource.scope.root, **({"polling": True} if polling else {}))
        if upstream.status not in {200, 206, 416}:
            code = {404: "not-found", 403: "not-regular-file", 413: "too-large"}.get(upstream.status)
            if code is None:
                raise HTTPException(502, "Executor file read failed")
            return _rpc_error(rpc_id, code=f"workspace-file/{code}", message="Workspace file could not be read",
                details={"path": path, **({"limit": MAX_UPLOAD_BYTES} if code == "too-large" else {}),
                    **({"kind": "other"} if code == "not-regular-file" else {})})
        metadata = file_metadata(path, upstream.headers)
        if method == "stat":
            return _rpc_ok(rpc_id, metadata)
        if method == "read":
            page = await text_page(upstream.content.iter_chunked(64 * 1024), offset, limit)
            return _rpc_ok(rpc_id, {**metadata, **page})
        if method != "readBytes":
            raise ValueError("Unsupported workspace resource operation")
        if upstream.status == 416 and offset < metadata["bytes"]:
            raise ValueError("Executor refused a valid byte window")
        eof = byte_range is None or offset + int(upstream.headers.get("content-length", "0")) >= metadata["bytes"]
        if upstream.status == 416:
            return binary_response(rpc_id, {**metadata, "offset": offset, "eof": True})
        response = binary_response(rpc_id, {**metadata, "offset": offset, "eof": eof}, upstream)
        upstream = None
        return response
    except (UnicodeDecodeError, ValueError) as error:
        return _rpc_error(rpc_id, code="workspace-file/not-text" if isinstance(error, UnicodeDecodeError) or "binary" in str(error) else "gateway/bad-request",
            message=str(error), details={"path": path})
    except HTTPException as error:
        if error.status_code == 499:
            return Response(status_code=499)
        return _rpc_error(rpc_id, code="workspace-file/too-large" if error.status_code == 413 else "gateway/internal",
            message=str(error.detail), details={"path": path, "limit": MAX_PAGE_BYTES})
    finally:
        if upstream is not None:
            upstream.release()


async def _proxy_executor_host_rpc(
    request: Request,
    user,
    context: DshChatContext,
    envelope: dict,
    *,
    polling: bool = False,
) -> Response:
    """Serve DSH's chat filesystem RPCs from the user's executor."""

    rpc_id = envelope.get("rpcId")
    method = envelope.get("method")
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="DSH workspace RPC payload is invalid",
            details={"issues": []},
        )
    path = _workspace_rpc_path(context, payload.get("path"))
    if path is None:
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="DSH workspace path is invalid",
            details={"issues": []},
        )
    name = payload.get("name")
    if method == "host.createDirectory" and not _workspace_name_is_safe(name):
        return _rpc_error(
            rpc_id,
            code="bad-request",
            message="host.createDirectory requires one directory name",
            details={"issues": []},
        )

    try:
        target = await _resolve_terminal_target(
            request,
            user,
            context_id=context.terminal_context_id,
            **({"polling": True} if polling else {}),
        )
        terminal_id = _terminal_session_id(
            str(user.id), context.chat_id, context.workspace_root
        )
        if method == "host.listDirectory":
            target, list_status, list_body = (
                await _executor_workspace_read_with_route_retry(
                    request,
                    user,
                    context,
                    target,
                    lambda current_target: _terminal_workspace_listing(
                        current_target, terminal_id, context, path,
                        **({"polling": True} if polling else {}),
                    ),
                    **({"polling": True} if polling else {}),
                )
            )
            if list_status >= 400:
                return _rpc_error(
                    rpc_id,
                    code="directory-unreadable",
                    message="the requested conversation directory is unavailable",
                    details={"path": path},
                )
            listing = _terminal_json_object(list_body)
            raw_entries = listing.get("entries") if listing is not None else None
            if not isinstance(raw_entries, list):
                return _rpc_error(
                    rpc_id,
                    code="internal",
                    message="WanglabAI received an invalid directory listing",
                    details={},
                )
            entries, truncated = _workspace_directory_entries(
                context, path, raw_entries
            )
            return _rpc_ok(
                rpc_id,
                {
                    "path": path,
                    "home": context.workspace_root,
                    "crumbs": _workspace_directory_crumbs(context, path),
                    "entries": entries,
                    "truncated": truncated,
                },
            )

        if method == "host.createDirectory":
            child = os.path.normpath(os.path.join(path, name))
            if not _workspace_path_is_scoped(context, child):
                return _rpc_error(
                    rpc_id,
                    code="directory-outside-workspace",
                    message="directory access is limited to the current conversation workspace",
                    details={
                        "sessionId": context.harness_session_id,
                        "path": child,
                    },
                )
            target, parent_status, parent_body = (
                await _executor_workspace_read_with_route_retry(
                    request,
                    user,
                    context,
                    target,
                    lambda current_target: _terminal_workspace_listing(
                        current_target, terminal_id, context, path
                    ),
                )
            )
            parent_listing = _terminal_json_object(parent_body)
            parent_entries = (
                parent_listing.get("entries") if parent_listing is not None else None
            )
            if parent_status >= 400 or not isinstance(parent_entries, list):
                return _rpc_error(
                    rpc_id,
                    code="directory-unreadable",
                    message="the parent conversation directory is unavailable",
                    details={"path": path},
                )
            if any(
                isinstance(item, dict) and item.get("name") == name
                for item in parent_entries
            ):
                return _rpc_error(
                    rpc_id,
                    code="directory-exists",
                    message=f'directory "{name}" already exists',
                    details={"path": child},
                )
            create_status, _create_body = await _terminal_http(
                target,
                "POST",
                "files/mkdir",
                terminal_id,
                payload={"path": child},
            )
            if create_status >= 400:
                return _rpc_error(
                    rpc_id,
                    code="directory-create-failed",
                    message="WanglabAI could not create the conversation directory",
                    details={"path": child},
                )
            return _rpc_ok(rpc_id, {"path": child})

        if method == "host.readFile":
            target, read_status, content = (
                await _executor_workspace_read_with_route_retry(
                    request,
                    user,
                    context,
                    target,
                    lambda current_target: _terminal_http(
                        current_target,
                        "GET",
                        "files/view",
                        terminal_id,
                        query={"path": path},
                        max_response_bytes=_WORKSPACE_FILE_MAX_BYTES,
                    ),
                )
            )
            if read_status == status.HTTP_404_NOT_FOUND:
                return _workspace_file_error(
                    rpc_id,
                    context,
                    path,
                    code="file-not-found",
                    message="the requested conversation file was not found",
                )
            if read_status == status.HTTP_413_CONTENT_TOO_LARGE:
                return _workspace_file_error(
                    rpc_id,
                    context,
                    path,
                    code="file-too-large",
                    message=f"file exceeds the {_WORKSPACE_FILE_MAX_BYTES} byte preview limit",
                )
            if read_status >= 400:
                return _workspace_file_error(
                    rpc_id,
                    context,
                    path,
                    code="file-unreadable",
                    message="the requested conversation file is unreadable",
                )
            media_type = _workspace_media_type(path)
            text_content: str | None = None
            try:
                text_content = content.decode("utf-8")
            except UnicodeDecodeError:
                if _workspace_media_type_is_text(media_type):
                    return _workspace_file_error(
                        rpc_id,
                        context,
                        path,
                        code="file-unreadable",
                        message="the requested text file is not valid UTF-8",
                    )
            if text_content is not None and (
                _workspace_media_type_is_text(media_type)
                or media_type == "application/octet-stream"
            ):
                encoding = "utf8"
                encoded_content = text_content
                if media_type == "application/octet-stream":
                    media_type = "text/plain"
            else:
                encoding = "base64"
                encoded_content = base64.b64encode(content).decode("ascii")
            return _rpc_ok(
                rpc_id,
                {
                    "path": path,
                    "mediaType": media_type,
                    "encoding": encoding,
                    "content": encoded_content,
                    "size": len(content),
                },
            )
    except _WorkspaceExecutorIdle:
        raise
    except Exception as error:
        log.info(
            "Executor workspace RPC %s unavailable for user %s: %s",
            method,
            user.id,
            error,
        )
        return _rpc_error(
            rpc_id,
            code="internal",
            message="WanglabAI conversation workspace is reconnecting",
            details={},
        )

    return _rpc_error(
        rpc_id,
        code="bad-request",
        message="unsupported WanglabAI workspace RPC",
        details={"issues": []},
    )


async def _delete_terminal(
    target: DshProxyTarget,
    terminal_id: str,
) -> None:
    status_code, body = await _terminal_http(
        target, "DELETE", f"api/terminals/{terminal_id}", terminal_id
    )
    if status_code not in {200, 204, 404}:
        raise HTTPException(
            status_code=502,
            detail=_terminal_failure(body, "Could not close terminal"),
        )


async def _expire_unattached_terminal(
    key: tuple[int, str, str],
    lease: str,
    redis,
    target: DshProxyTarget,
    terminal_id: str,
) -> None:
    try:
        await asyncio.sleep(_TERMINAL_ATTACH_TIMEOUT_SECONDS)
        lock = _terminal_locks.setdefault(key, asyncio.Lock())
        async with lock:
            async with _terminal_distributed_lock(redis, terminal_id):
                if await _terminal_lease_matches(redis, key, terminal_id, lease, "created"):
                    await _delete_terminal(target, terminal_id)
                    await _release_terminal_lease(redis, key, terminal_id, lease, "created")
    except asyncio.CancelledError:
        return
    except Exception:
        # Never delete a PTY when shared ownership could not be proven.
        log.warning("Could not expire unattached WangH terminal", exc_info=True)
    finally:
        task = _terminal_expiry_tasks.get(key)
        if task is asyncio.current_task():
            _terminal_expiry_tasks.pop(key, None)


async def _monitor_terminal_lease(
    websocket: WebSocket,
    redis,
    key: tuple[int, str, str],
    terminal_id: str,
    lease: str,
) -> None:
    failures = 0
    while True:
        await asyncio.sleep(_TERMINAL_LEASE_CHECK_SECONDS)
        try:
            current = await _refresh_terminal_lease(redis, key, terminal_id, lease)
            failures = 0
        except asyncio.CancelledError:
            raise
        except Exception:
            failures += 1
            if failures < 3:
                continue
            current = False
            log.warning("Lost WangH terminal lease coordination", exc_info=True)
        if current:
            continue
        try:
            await websocket.close(code=4409, reason="Terminal lease expired")
        except RuntimeError:
            pass
        return


def _request_headers(request: Request, target: DshProxyTarget) -> dict[str, str]:
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() in _REQUEST_HEADERS
    }
    headers["Accept-Encoding"] = "identity"
    headers.update(target.headers)
    return headers


def _response_headers(headers: "aiohttp.typedefs.LooseHeaders") -> dict[str, str]:
    return {
        str(key): str(value)
        for key, value in headers.items()
        if str(key).lower()
        not in _HOP_BY_HOP_HEADERS
        | {
            "content-length",
            "set-cookie",
            "x-frame-options",
        }
    }


@lru_cache(maxsize=1)
def _browser_compatibility_script() -> str:
    """Reuse the outer page's compatibility prelude before iframe startup."""
    script = (Path(__file__).resolve().parent.parent / "static" / "loader.js").read_text(
        encoding="utf-8"
    )
    return re.sub(
        r"</script", lambda match: "<\\/" + match.group(0)[2:], script, flags=re.IGNORECASE
    )


def rewrite_dsh_html(
    html: str,
    base_path: str = DSH_WEB_BASE_PATH,
    *,
    static_base_path: Optional[str] = None,
    session_id: Optional[str] = None,
    storage_namespace: Optional[str] = None,
    embedded: bool = False,
    read_only: bool = False,
    workspace_root: Optional[str] = None,
    model_icon_url: Optional[str] = None,
    model_identity: Optional[dict[str, object]] = None,
    model_description: Optional[str] = None,
    conversation_heading: Optional[str] = None,
    model_icon_urls: Optional[dict[str, str]] = None,
    model_icon_by_id: Optional[dict[str, str]] = None,
    model_directory_cache_key: Optional[str] = None,
    model_directory_revision: Optional[str] = None,
    chat_title: Optional[str] = None,
    workspace: Optional[dict[str, object]] = None,
    access_session_ids: Optional[list[str]] = None,
) -> str:
    """Make DSH's root-relative Web entry safe below WangH's proxy prefix.

    The optional globals are emitted for a chat-scoped surface.  The default
    base path remains useful to isolated rewrite tests, but WangH exposes no
    unscoped browser route.
    """

    normalized = "/" + base_path.strip("/")
    static_normalized = (
        "/" + static_base_path.strip("/")
        if static_base_path is not None
        else normalized
    )
    assignments = ["window.__DSH_BASE_PATH__ = " f"{_json_script_value(normalized)}"]
    if static_base_path is not None:
        assignments.append(
            "window.__DSH_STATIC_BASE_PATH__ = "
            f"{_json_script_value(static_normalized)}"
        )
    if session_id:
        assignments.append(
            "window.__DSH_SESSION_ID__ = " f"{_json_script_value(str(session_id))}"
        )
    if storage_namespace:
        assignments.append(
            "window.__DSH_STORAGE_NAMESPACE__ = "
            f"{_json_script_value(str(storage_namespace))}"
        )
    if embedded:
        assignments.append("window.__DSH_EMBEDDED__ = true")
        # The editor starts this script only when an Office tab is opened.
        # Keep the configured public path so custom proxy prefixes also work.
        office_url = os.environ.get("ONLYOFFICE_PUBLIC_URL", "").rstrip("/")
        if office_url:
            assignments.append("window.__DSH_ONLYOFFICE_PUBLIC_URL__ = "
                               f"{_json_script_value(office_url)}")
        access = scoped_access_baseline(
            access_session_ids if access_session_ids is not None else [str(session_id or '')],
            read_only=read_only,
        )
        # Replace the Host-owned injection before any Client module reads it.
        html = re.sub(
            r'<script\b[^>]*>\s*(?:globalThis|window)(?:\[\s*[\"\']__DSH_REMOTE_ACCESS__[\"\']\s*\]|\.__DSH_REMOTE_ACCESS__)\s*=.*?</script\s*>',
            '', html, flags=re.IGNORECASE | re.DOTALL,
        )
        assignments.append("window.__DSH_REMOTE_ACCESS__ = " f"{_json_script_value(access)}")
    if read_only:
        assignments.append("window.__DSH_READ_ONLY__ = true")
    if workspace_root:
        assignments.append(
            "window.__DSH_WORKSPACE_ROOT__ = "
            f"{_json_script_value(str(workspace_root))}"
        )
    if model_icon_url:
        assignments.append(
            "window.__DSH_MODEL_ICON_URL__ = "
            f"{_json_script_value(str(model_icon_url))}"
        )
    if model_identity is not None:
        assignments.append(
            "window.__DSH_MODEL_IDENTITY__ = " f"{_json_script_value(model_identity)}"
        )
    if model_description:
        assignments.append(
            "window.__DSH_MODEL_DESCRIPTION__ = "
            f"{_json_script_value(str(model_description))}"
        )
    if conversation_heading:
        assignments.append(
            "window.__DSH_CONVERSATION_HEADING__ = " f"{_json_script_value(conversation_heading)}"
        )
    if model_icon_urls is not None:
        assignments.append(
            "window.__DSH_MODEL_ICON_URLS__ = " f"{_json_script_value(model_icon_urls)}"
        )
    if model_icon_by_id is not None:
        assignments.append(
            "window.__DSH_MODEL_ICON_BY_ID__ = "
            f"{_json_script_value(model_icon_by_id)}"
        )
    if model_directory_cache_key:
        assignments.append(
            "window.__DSH_MODEL_DIRECTORY_CACHE_KEY__ = "
            f"{_json_script_value(str(model_directory_cache_key))}"
        )
    if model_directory_revision:
        assignments.append(
            "window.__DSH_MODEL_DIRECTORY_REVISION__ = "
            f"{_json_script_value(str(model_directory_revision))}"
        )
    if chat_title:
        assignments.append(
            "window.__WANGH_CHAT_TITLE__ = " f"{_json_script_value(str(chat_title))}"
        )
    if workspace is not None:
        assignments.append(
            "window.__WANGH_WORKSPACE__ = " f"{_json_script_value(workspace)}"
        )
    if len(assignments) == 1:
        bootstrap = f"<script>{assignments[0]}</script>"
    else:
        bootstrap = f"<script>{'; '.join(assignments)};</script>"
    bootstrap = f"<script>{_browser_compatibility_script()}</script>{bootstrap}"
    head = re.search(r"<head(?:\s[^>]*)?>", html, flags=re.IGNORECASE)
    if head is not None:
        html = f"{html[:head.end()]}{bootstrap}{html[head.end():]}"
    else:
        html = f"{bootstrap}{html}"

    # Vite entry assets and the PWA metadata are HTML attributes.  The DSH
    # boot graph is an inline JSON object whose bundle URLs live under
    # /plugins.  Keep API links chat-scoped, while immutable browser assets
    # use one stable authenticated prefix shared by every chat.
    def rewrite_attribute(match: re.Match[str]) -> str:
        prefix = match.group("prefix")
        path = match.group("path").removeprefix("./").lstrip("/")
        if static_base_path is not None and (
            path.startswith("assets/")
            or path.startswith("plugins/")
            or path in _STATIC_DOCUMENT_PATHS
        ):
            return f"{prefix}{static_normalized}/{path}"
        return f"{prefix}{normalized}/{path}"

    html = re.sub(
        r"(?P<prefix>\b(?:src|href)\s*=\s*['\"])(?P<path>/(?!/)[^'\"]*|(?:\./)?(?:assets|plugins)/[^'\"]*)",
        rewrite_attribute,
        html,
        flags=re.IGNORECASE,
    )
    plugin_prefix = static_normalized if static_base_path is not None else normalized
    html = html.replace('"/plugins/', f'"{plugin_prefix}/plugins/')
    html = html.replace("'/plugins/", f"'{plugin_prefix}/plugins/")
    html = html.replace('"plugins/', f'"{plugin_prefix}/plugins/')
    html = html.replace("'plugins/", f"'{plugin_prefix}/plugins/")
    html = html.replace('"./plugins/', f'"{plugin_prefix}/plugins/')
    html = html.replace("'./plugins/", f"'{plugin_prefix}/plugins/")
    return html


def _is_html(content_type: str) -> bool:
    return content_type.split(";", 1)[0].strip().lower() == "text/html"


def _is_private_path(path: str, content_type: str) -> bool:
    normalized = path.strip("/")
    return _is_html(content_type) or any(
        normalized == prefix or normalized.startswith(f"{prefix}/")
        for prefix in _PRIVATE_PATH_PREFIXES
    )


def _is_static_resource_path(path: str, query: str = "") -> bool:
    """Whether *path* is immutable DSH browser output, not an RPC channel."""

    normalized = path.strip("/")
    if normalized in _STATIC_DOCUMENT_PATHS:
        return False
    if normalized == "plugins/events" or normalized.startswith("plugins/events/"):
        return False
    if normalized.startswith("assets/"):
        return True
    if normalized == "plugins":
        # DSH batches use /plugins/??package/client.js,...&rev=revision.
        if not query.startswith("?"):
            return False
        bundles = query[1:].split("&", 1)[0].split(",")
    elif normalized.startswith("plugins/"):
        plugin_path = normalized.removeprefix("plugins/")
        asset = re.fullmatch(r"(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*/assets/(.+)", plugin_path)
        if asset is not None:
            parts = asset[1].split("/")
            return (
                re.search(r"-[0-9a-f]{12}\.[a-zA-Z0-9]+$", parts[-1]) is not None
                and all(part and part not in {".", ".."} and "\\" not in part and "\x00" not in part for part in parts)
            )
        bundles = [plugin_path]
    else:
        return False
    # Match the package bundles, lazy chunks, and maps served by DSH's registry.
    # Other plugin endpoints must retain their own authentication/cache policy.
    return all(
        re.fullmatch(
            r"(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*/"
            r"client(?:\.[A-Za-z0-9][A-Za-z0-9._-]*)?\.js(?:\.map)?",
            bundle,
        ) is not None
        for bundle in bundles
    )


def _static_cache_control(path: str, status_code: int, content_type: str, query: str = "") -> str | None:
    """Return a browser cache policy for a successful immutable file response."""

    if not _is_static_resource_path(path, query):
        return None
    if status_code < 200 or status_code >= 400 or _is_html(content_type):
        # Never cache a frontend fallback page under an asset URL.
        return None
    return "private, max-age=31536000, immutable"


async def _release_response(response: aiohttp.ClientResponse) -> None:
    response.release()


def _valid_native_upload_image(value) -> bool:
    """Check RC1's normalized image receipt without equating it to original bytes."""
    def integer(number):
        return type(number) is int and 0 <= number <= 2**53 - 1

    if not isinstance(value, dict):
        return False
    dimensions = value.get("originalDimensions")
    return (
        isinstance(value.get("attachmentId"), str)
        and re.fullmatch(r"sha256:[0-9a-f]{64}", value["attachmentId"]) is not None
        and isinstance(value.get("mediaType"), str)
        and value.get("mediaType") in _DSH_IMAGE_MEDIA_TYPES
        and all(integer(value.get(key)) for key in ("bytes", "width", "height"))
        and ("name" not in value or isinstance(value["name"], str))
        and ("originalDimensions" not in value or isinstance(dimensions, dict)
             and all(integer(dimensions.get(key)) for key in ("width", "height")))
    )


async def _proxy_native_file_upload(request, user, context):
    """Use the existing draft store and stream the same bytes to DSH's receipt owner."""
    from starlette.datastructures import Headers, UploadFile
    from open_webui.routers.dsh_attachments import stage_attachment, discard_attachment
    from open_webui.models.files import File as FileRecord, Files
    from open_webui.internal.db import get_db
    import tempfile
    import shutil

    session_id = request.query_params.get("sessionId")
    name = request.query_params.get("name") or "file"
    media_type = request.query_params.get("mediaType")
    if request.method != "POST" or not _scoped_session_allowed(context, session_id):
        raise HTTPException(403, "Upload requires an owned session")
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/octet-stream":
        raise HTTPException(415, "Upload requires raw file bytes")
    if not _workspace_name_is_safe(name):
        raise HTTPException(400, "Invalid attachment name")
    name = "".join(character for character in name if ord(character) >= 32 and ord(character) != 127).strip()
    if media_type is None:
        name = re.sub(r'[<>:"|?*]', "_", name).rstrip(". ")
        if re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", name.split(".", 1)[0].rstrip(". "), re.IGNORECASE):
            name = "_" + name
    name = _truncate_attachment_name(name, "Invalid attachment name")
    if media_type is None:
        name = name.rstrip(". ")
    name = name if _workspace_name_is_safe(name) else "file"
    try:
        declared = int(request.headers["content-length"]) if "content-length" in request.headers else None
    except ValueError as error:
        raise HTTPException(400, "Invalid upload size") from error
    available = await asyncio.to_thread(lambda: shutil.disk_usage(tempfile.gettempdir()).free)
    if declared is not None and (declared < 0 or declared > MAX_UPLOAD_BYTES):
        raise HTTPException(413, "File exceeds the 50 MB limit")
    if declared is not None and declared > available:
        raise HTTPException(507, "Insufficient storage space")
    staged = None
    try:
        with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as spool:
            size, digest = 0, hashlib.sha256()
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "File exceeds the 50 MB limit")
                if size > available:
                    raise HTTPException(507, "Insufficient storage space")
                digest.update(chunk)
                await asyncio.to_thread(spool.write, chunk)
            if declared is not None and declared != size:
                raise HTTPException(400, "Upload size changed during transfer")
            spool.seek(0)
            staged = await stage_attachment(request, UploadFile(spool, size=size, filename=name,
                headers=Headers({"content-type": media_type}) if media_type is not None else None), user)
        stored = await asyncio.to_thread(Files.get_file_by_id, staged["id"])
        target = await _resolve_target(request, user, context_id=context.terminal_context_id,
            affinity_key=context.harness_session_id, agent_session=context.session)
        session = await _get_proxy_session()
        upload_query = {"sessionId": session_id, "name": name}
        if media_type is not None:
            upload_query["mediaType"] = media_type
        with open(stored.path, "rb") as source:
            async def chunks():
                while chunk := await asyncio.to_thread(source.read, 64 * 1024):
                    yield chunk
            async with session.post(_upstream_url(target, "api/session/uploadFileBinary",
                urlencode(upload_query)), data=chunks(),
                headers={**target.headers, "Content-Type": "application/octet-stream", "Content-Length": str(size),
                    "Accept-Encoding": "identity"}, auto_decompress=True) as upstream:
                result = await upstream.json()
                if upstream.status != 200 or not isinstance(result, dict):
                    raise HTTPException(502, "Attachment receipt could not be created")
                error = result.get("error")
                if result.get("ok") is False and isinstance(error, dict) and (
                    isinstance(error.get("code"), str) and isinstance(error.get("message"), str)
                    and isinstance(error.get("details"), dict)
                ):
                    await discard_attachment(staged["id"], user)
                    staged = None
                    return Response(json.dumps(result, ensure_ascii=True, separators=(",", ":")),
                        media_type="application/json", headers={"Cache-Control": "private, no-store"})
                if result.get("ok") is not True:
                    raise HTTPException(502, "Attachment receipt could not be created")
        value = result.get("value")
        if not isinstance(value, dict):
            raise HTTPException(502, "Invalid attachment receipt")
        receipt_id = value.get("receiptId")
        from open_webui.utils.dsh_file_attachments import native_file_reference

        original_ref = {"attachmentId": "sha256:" + digest.hexdigest(), "name": name, "bytes": size}
        image_ref = value.get("image") if media_type is not None else None
        file_ref = native_file_reference(value.get("file") if media_type is None else original_ref)
        if (not isinstance(receipt_id, str) or not receipt_id or file_ref is None
            or media_type is None and (file_ref["attachmentId"] != original_ref["attachmentId"] or file_ref["bytes"] != size)
            or media_type is not None and not _valid_native_upload_image(image_ref)):
            raise HTTPException(502, "Invalid attachment receipt")
        def bind_receipt():
            with get_db() as db:
                record = db.query(FileRecord).filter_by(id=staged["id"], user_id=str(user.id)).with_for_update().one()
                meta = dict(record.meta)
                meta["data"] = {**meta["data"], "native_receipt_id": receipt_id,
                    "native_session_id": session_id, "native_file_ref": file_ref}
                if image_ref is not None:
                    meta["data"]["native_image_ref"] = image_ref
                record.meta = meta
                db.commit()
        await asyncio.to_thread(bind_receipt)
        return Response(json.dumps(result, ensure_ascii=True, separators=(",", ":")),
            media_type="application/json", headers={"Cache-Control": "private, no-store"})
    except BaseException:
        if staged is not None:
            await discard_attachment(staged["id"], user)
        raise


def _truncate_attachment_name(name, invalid_detail):
    try:
        stem, suffix = os.path.splitext(name)
        stem_budget = 255 - len(suffix.encode("utf-8"))
        if stem_budget < 1:
            raise HTTPException(400, invalid_detail)
        return stem.encode("utf-8")[:stem_budget].decode("utf-8", errors="ignore") + suffix
    except UnicodeEncodeError as error:
        raise HTTPException(400, invalid_detail) from error


def _prompt_image_name(part):
    extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}[part["mediaType"]]
    name = os.path.basename((part.get("name") or "image" + extension).replace("\\", "/"))
    name = "".join(character for character in name if ord(character) >= 32 and ord(character) != 127).strip()
    name = _truncate_attachment_name(name, "Invalid image filename")
    return name if _workspace_name_is_safe(name) else "image" + extension


def _prompt_image_identity(user_id, session_id, part, data):
    return hashlib.sha256(json.dumps(
        [str(user_id), session_id, _prompt_image_name(part), part["mediaType"], hashlib.sha256(data).hexdigest()],
        ensure_ascii=True, separators=(",", ":"),
    ).encode()).hexdigest()


def _prompt_image_source(chat_id, session_id, request_id, index):
    return hashlib.sha256(json.dumps([chat_id, session_id, request_id, index], separators=(",", ":")).encode()).hexdigest()


def _bind_prompt_image_source(user_id, file_id, source_key):
    from open_webui.internal.db import get_db
    from open_webui.models.files import File as FileRecord

    with get_db() as db:
        record = db.query(FileRecord).filter_by(id=file_id, user_id=str(user_id)).with_for_update().one()
        metadata = dict(record.meta)
        aliases = dict(metadata["data"].get("native_prompt_image_sources") or {})
        aliases.pop(source_key, None)
        aliases[source_key] = True
        # Older occurrences can still use the authorized run or normalized fallback.
        metadata["data"] = {**metadata["data"], "native_prompt_image_sources": dict(list(aliases.items())[-32:])}
        record.meta = metadata
        db.commit()


def _owned_native_prompt_files(user, session_id, receipt_ids):
    from open_webui.models.files import File as FileRecord
    from open_webui.internal.db import get_db

    with get_db() as db:
        return {record.meta["data"]["native_receipt_id"]: (record.id,
            (record.meta["data"].get("native_file_ref") or {}).get("name") or record.filename,
            isinstance(record.meta["data"].get("native_image_ref"), dict))
            for record in db.query(FileRecord).filter(
            FileRecord.user_id == str(user.id),
            FileRecord.meta["data"]["native_session_id"].as_string() == session_id,
            FileRecord.meta["data"]["native_receipt_id"].as_string().in_(receipt_ids)).all()}


async def _commit_native_prompt_images(
    request, user, context, session_id, content, *, request_id=None, retained_images=None,
):
    """Retain inline image bytes at the current Executor destination beside the visual input.

    Original uploads are reused by owner, native session, name, media type, and
    content identity across retries. Weak locks serialize admission within the
    WebUI process; durable attachment destinations survive process restarts.
    """
    if not any(part["type"] == "image" for part in content):
        return content
    from io import BytesIO
    from starlette.datastructures import Headers, UploadFile
    from open_webui.routers.dsh_attachments import stage_attachment, commit_attachment, discard_attachment
    from open_webui.models.files import File as FileRecord
    from open_webui.internal.db import get_db

    stage_request = Request({**request.scope, "query_string": b""})
    receipt_ids = [part["receiptId"] for part in content
        if part["type"] == "file" and "receiptId" in part] if request_id else []
    receipt_files = await asyncio.to_thread(_owned_native_prompt_files, user, session_id, receipt_ids) if receipt_ids else {}
    image_receipts = {receipt_id for receipt_id, record in receipt_files.items() if record[2]}
    output = []
    image_index, source_image_index = 0, 0
    for part in content:
        if part["type"] != "image":
            if part["type"] == "file" and part.get("receiptId") in image_receipts:
                source_image_index += 1
            output.append(part)
            continue
        name = _prompt_image_name(part)
        data = base64.b64decode(part["data"], validate=True)
        identity = _prompt_image_identity(user.id, session_id, part, data)
        retained = (retained_images or {}).get(image_index)
        source_key = _prompt_image_source(context.chat_id, session_id, request_id, source_image_index) if request_id else None
        image_index += 1
        source_image_index += 1

        def retained_id():
            with get_db() as db:
                record = db.query(FileRecord).filter(
                    FileRecord.user_id == str(user.id),
                    FileRecord.meta["data"]["native_prompt_image_identity"].as_string() == identity,
                ).first()
                return record.id if record is not None else None

        def bind_original(file_id):
            with get_db() as db:
                record = db.query(FileRecord).filter_by(id=file_id, user_id=str(user.id)).with_for_update().one()
                metadata = dict(record.meta)
                metadata["data"] = {**metadata["data"], "native_prompt_image_identity": identity}
                record.meta = metadata
                db.commit()

        lock_key = (id(asyncio.get_running_loop()), str(user.id), identity)
        lock = _prompt_image_locks.setdefault(lock_key, asyncio.Lock())
        async with lock:
            file_id = retained or await asyncio.to_thread(retained_id)
            if file_id is None:
                upload = UploadFile(BytesIO(data), size=len(data), filename=name,
                    headers=Headers({"content-type": part["mediaType"]}))
                try:
                    staged = await stage_attachment(stage_request, upload, user)
                finally:
                    await upload.close()
                file_id = staged["id"]
                try:
                    await asyncio.to_thread(bind_original, file_id)
                except BaseException:
                    await discard_attachment(file_id, user)
                    raise
            committed = await commit_attachment(request, context.chat_id, file_id, user)
            if source_key is not None:
                await asyncio.to_thread(_bind_prompt_image_source, user.id, file_id, source_key)
        output.append({**part, "name": name})
        output.append({"type": "text", "text": "\n<wangh-workspace-file>" + json.dumps(
            {"name": name, "path": committed["absolute_path"]}, ensure_ascii=False, separators=(",", ":"),
        ) + "</wangh-workspace-file>\n"})
    return output


async def _commit_native_prompt_files(request, user, context, session_id, content, *, request_id=None):
    """Keep native file references and reuse the existing workspace commit path."""
    from open_webui.routers.dsh_attachments import commit_attachment
    receipt_ids = [part["receiptId"] for part in content if part["type"] == "file"]
    if not receipt_ids:
        return content
    owned = await asyncio.to_thread(_owned_native_prompt_files, user, session_id, receipt_ids)
    if set(owned) != set(receipt_ids):
        raise HTTPException(403, "File receipt does not belong to this conversation")
    output = []
    image_index = 0
    for part in content:
        output.append(part)
        if part["type"] == "image":
            image_index += 1
        if part["type"] == "file":
            file_id, name, is_image = owned[part["receiptId"]]
            committed = await commit_attachment(request, context.chat_id, file_id, user)
            if is_image:
                if request_id:
                    source_key = _prompt_image_source(context.chat_id, session_id, request_id, image_index)
                    await asyncio.to_thread(_bind_prompt_image_source, user.id, file_id, source_key)
                image_index += 1
            path = committed["absolute_path"]
            output.append({"type": "text", "text": "\n<wangh-workspace-file>" + json.dumps(
                {"name": name, "path": path}, ensure_ascii=False,
                separators=(",", ":"),
            ) + "</wangh-workspace-file>\n"})
    return output


async def _proxy_owned_post_json(
    request: Request, path: str, user, context: DshChatContext, payload: dict,
) -> Response:
    """Send an already-authorized plugin JSON request to this chat's worker."""
    target = await _resolve_target(request, user, context_id=context.terminal_context_id,
        affinity_key=context.harness_session_id, agent_session=context.session)
    session = await _get_proxy_session()
    try:
        upstream = await session.request("POST", _upstream_url(target, path, ""),
            headers={**_request_headers(request, target), "Content-Type": "application/json"},
            data=json.dumps(payload, ensure_ascii=True).encode(), allow_redirects=False)
        try:
            body = await upstream.read()
        finally:
            upstream.release()
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        raise HTTPException(503, "Owned conversation route is temporarily unavailable") from error
    return Response(body, status_code=upstream.status,
        headers={"Content-Type": "application/json", "Cache-Control": "private, no-store"})


async def _proxy_rewind_request(request: Request, path: str, user, context: DshChatContext | None) -> Response:
    """Carry the plugin's existing Fetch contract through the owned chat route."""
    routes = {
        "api/dsh-rewind/candidates": ({"sessionId"}, {"sessionId"}),
        "api/dsh-rewind/v1/preview": ({"sessionId", "seq", "messageId"}, {"sessionId"}),
        "api/dsh-rewind/v1/commit": (
            {"sessionId", "seq", "messageId", "headSeq", "mode"}, {"sessionId", "headSeq", "mode"},
        ),
    }
    if (context is None or request.method != "POST"
        or str(_session_value(context.session, "user_id") or "") != str(user.id)):
        raise HTTPException(403, "Rewind requires an owned conversation")
    try:
        payload = await request.json()
    except ClientDisconnect:
        return Response(status_code=499)
    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(400, "Invalid rewind request") from error
    allowed, required = routes[path]
    if (not isinstance(payload, dict) or not required.issubset(payload)
        or not set(payload).issubset(allowed)):
        raise HTTPException(400, "Invalid rewind request fields")
    if (not isinstance(payload["sessionId"], str)
        or not _scoped_session_allowed(context, payload["sessionId"])):
        raise HTTPException(403, "Rewind is limited to this conversation")
    if path != "api/dsh-rewind/candidates" and (("seq" in payload) == ("messageId" in payload)):
        raise HTTPException(400, "Give either seq or messageId")
    if "messageId" in payload and (not isinstance(payload["messageId"], str) or not payload["messageId"]):
        raise HTTPException(400, "Invalid rewind message id")
    if any(type(payload[key]) is not int or payload[key] < 0 for key in ("seq", "headSeq") if key in payload):
        raise HTTPException(400, "Invalid rewind position")
    if "mode" in payload and payload["mode"] != "conversation":
        raise HTTPException(400, "Workspace files are not part of conversation rewind")
    return await _proxy_owned_post_json(request, path, user, context, payload)


async def _proxy_context_request(request: Request, path: str, user, context: DshChatContext | None) -> Response:
    """Forward Context reads only for sessions already scoped to this owned chat."""
    routes = {
        "api/dsh-context/detail": ({"sessionId", "head"}, {"sessionId"}),
        "api/dsh-context/delta": ({"sessionId", "seq", "baseSeq"}, {"sessionId", "seq", "baseSeq"}),
        "api/dsh-context/facts": ({"sessionId", "parts", "window"}, {"sessionId"}),
        "api/dsh-context/history": ({"sessionId", "part", "beforeSeq", "beforeIndex", "limit"}, {"sessionId", "part"}),
        "api/dsh-context/commands": ({"sessionId", "beforeSeq", "limit"}, {"sessionId"}),
        "api/dsh-context/attachment": ({"sessionId", "attachmentId"}, {"sessionId", "attachmentId"}),
        "api/dsh-context/heads": ({"ids"}, {"ids"}),
    }
    if (context is None or request.method != "POST"
        or str(_session_value(context.session, "user_id") or "") != str(user.id)):
        raise HTTPException(403, "Context reads require an owned conversation")
    try:
        payload = await request.json()
    except ClientDisconnect:
        return Response(status_code=499)
    except (ValueError, UnicodeDecodeError) as error:
        raise HTTPException(400, "Invalid Context request") from error
    allowed, required = routes[path]
    if (not isinstance(payload, dict) or not required.issubset(payload)
        or not set(payload).issubset(allowed)):
        raise HTTPException(400, "Invalid Context request fields")
    if path == "api/dsh-context/heads":
        ids = payload["ids"]
        if (not isinstance(ids, list) or not ids or len(ids) > 64
            or any(not isinstance(session_id, str) or not session_id for session_id in ids)):
            raise HTTPException(400, "Invalid Context session ids")
        if any(not _scoped_session_allowed(context, session_id) for session_id in ids):
            raise HTTPException(403, "Context reads are limited to this conversation")
    elif (not isinstance(payload["sessionId"], str)
        or not _scoped_session_allowed(context, payload["sessionId"])):
        raise HTTPException(403, "Context reads are limited to this conversation")
    return await _proxy_owned_post_json(request, path, user, context, payload)


async def _proxy_http(
    request: Request,
    path: str,
    user,
    *,
    context: Optional[DshChatContext] = None,
) -> Response:
    draft = _draft_contexts.get((str(user.id), context.chat_id)) if context is not None else None
    initial_create = (
        path.strip("/") in {"api/session/create", "api/session.create"}
        and isinstance(draft, dict)
        and draft.get("native_harness_session_id") != context.harness_session_id
    )
    if not initial_create:
        return await _proxy_http_impl(request, path, user, context=context)
    try:
        # Include discovery, durable recovery and model selection in one
        # budget, leaving the embedding host time to receive a settled error.
        async with asyncio.timeout(_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS):
            return await _proxy_http_impl(request, path, user, context=context)
    except asyncio.TimeoutError as error:
        raise HTTPException(status_code=503, detail="WanglabAI conversation initialization timed out") from error


async def _proxy_http_impl(
    request: Request,
    path: str,
    user,
    *,
    context: Optional[DshChatContext] = None,
    recovered_create: bool = False,
) -> Response:
    catalog_tasks = []
    try:
        return await _proxy_http_request(
            request, path, user, context=context,
            recovered_create=recovered_create, catalog_tasks=catalog_tasks,
        )
    finally:
        for task in catalog_tasks:
            if not task.done():
                task.cancel()
        if catalog_tasks:
            await asyncio.gather(*catalog_tasks, return_exceptions=True)


async def _proxy_http_request(
    request: Request,
    path: str,
    user,
    *,
    context: Optional[DshChatContext] = None,
    recovered_create: bool = False,
    catalog_tasks: list[asyncio.Task],
) -> Response:
    # The trailing slash is part of DSH's /plugins/??... batch resource URL.
    wire_path = path.lstrip("/")
    if wire_path in {"api/dsh-rewind/candidates", "api/dsh-rewind/v1/preview", "api/dsh-rewind/v1/commit"}:
        return await _proxy_rewind_request(request, wire_path, user, context)
    if wire_path in {"api/dsh-context/detail", "api/dsh-context/delta", "api/dsh-context/facts",
                     "api/dsh-context/history", "api/dsh-context/commands", "api/dsh-context/attachment",
                     "api/dsh-context/heads"}:
        return await _proxy_context_request(request, wire_path, user, context)
    if _is_static_resource_path(wire_path, request.url.query):
        archived = await archived_static_response(request, wire_path)
        if archived is not None:
            return archived
    try:
        wire_version = browser_wire_version(request.headers.get(DSH_WIRE_HEADER))
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    if wire_path == "api/session/uploadFileBinary":
        if context is None:
            raise HTTPException(403, "Upload requires an owned chat")
        return await _proxy_native_file_upload(request, user, context)
    if wire_path == "api/file":
        if context is None or request.method not in {"GET", "HEAD"}:
            raise HTTPException(403, "File reads require an owned chat")
        return await _scoped_workspace_media(request, user, context)
    wire_envelope = None
    if wire_path.startswith("api/") and request.method not in {"GET", "HEAD"}:
        try:
            wire_envelope = json.loads(await request.body())
            if wire_envelope.get("method") != wire_path[4:]:
                raise ValueError("DSH Remote method does not match its path")
            if wire_path == "api/$events/result":
                payload = wire_envelope.get("payload")
                if not isinstance(payload, dict) or set(payload) != {"args"}:
                    raise ValueError("Invalid DSH interaction result")
                args = payload["args"]
                if not isinstance(args, dict) or set(args) != {"clientId", "eventId", "outcome"}:
                    raise ValueError("Invalid DSH interaction result")
                client_id, event_id = args["clientId"], args["eventId"]
                if not isinstance(client_id, str) or not client_id or not isinstance(event_id, str) or not event_id:
                    raise ValueError("Invalid DSH interaction correlation")
                key = (str(user.id), context.chat_id if context is not None else "", client_id, event_id)
                owner = _dsh_event_results.pop(key, None)
                if owner is None or owner.pending.pop(key[3], None) is None:
                    raise ValueError("This interaction does not belong to the current chat")
                owner.pending_streams.pop(key[3], None)
            else:
                decoded = internal_request(wire_envelope)
                if context is None:
                    raise ValueError("DSH Remote operations require an owned chat")
                if decoded["method"] == "session.models":
                    decoded["payload"]["sessionId"] = context.harness_session_id
                wire_envelope = decoded
                path = f"api/{decoded['method']}"
        except ClientDisconnect:
            return Response(status_code=499)
        except (ValueError, TypeError, AttributeError) as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
    if context is None and path.strip("/") == "api/sessionReferenceResolver/candidates":
        raise HTTPException(status_code=403, detail="Conversation references require an owned chat")
    if path.strip("/") in {"api/session.bindModel", "api/session.importHistory"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This operation is restricted to the runtime service",
        )
    request_body = None
    normalized_envelope = None
    requested_agent_mode: str | None = None
    target: DshProxyTarget | None = None
    catalog_task = None
    initial_mode_defaults = None
    draft = _draft_contexts.get((str(user.id), context.chat_id)) if context is not None else None
    initial_draft_create = (
        context is not None and path.strip("/") == "api/session.create"
        and isinstance(draft, dict)
        and draft.get("native_harness_session_id") != context.harness_session_id
    )
    if context is None and path.strip("/") in {
        "api/session.prompt",
        "api/commands/execute",
        "api/session.setPermission",
    }:
        # A bare DSH surface must never become an alternate execution path:
        # only a chat-scoped request can create an AgentRun and enter WangH's
        # model/credit/relay boundary.
        return _rpc_error(
            "wangh-unscoped-rpc",
            code="internal",
            message="DSH prompts must be opened from an owned WangH chat",
            details={},
        )
    if context is not None and path.strip("/") == "api/session.export":
        requested = request.query_params.get("sessionId")
        if requested != context.harness_session_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="WanglabAI session export is not available for this chat",
            )
    if (
        context is not None
        and request.method not in {"GET", "HEAD"}
        and path.strip("/").startswith("api/")
    ):
        # The DSH fetch carrier sends a JSON-RPC envelope.  Read it once for
        # WangH admission; Starlette's Request caches ``body()``, so a later
        # stream fallback remains safe for malformed/non-intercepted bodies.
        try:
            request_body = await request.body()
        except ClientDisconnect:
            # The browser can abort an in-flight RPC while switching chats.
            # Nothing remains to receive an error envelope, so finish this
            # request quietly instead of surfacing an ASGI traceback.
            return Response(status_code=499)
        try:
            envelope = wire_envelope if wire_envelope is not None else json.loads(request_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            if path.strip("/") == "api/session.prompt":
                return _rpc_error(
                    "wangh-invalid-rpc",
                    code="bad-request",
                    message="DSH request body is not valid JSON",
                    details={"issues": []},
                )
            envelope = None
        if path.strip("/") == "api/session.prompt":
            return await _handoff_scoped_prompt(request, user, context, envelope)
        if path.strip("/") == "api/sessionReferenceResolver/candidates":
            rejected = _validate_scoped_rpc_envelope(context, envelope, user)
            if rejected is not None:
                return rejected
            if envelope.get("method") != "sessionReferenceResolver/candidates":
                return _rpc_error(
                    envelope.get("rpcId"), code="bad-request",
                    message="DSH reference method does not match its path",
                    details={"issues": []},
                )
            # Answered from WangH's own rows, never the shared worker catalog:
            # only this owner's conversations in the current folder tree.
            from open_webui.utils.conversation_references import reference_candidates

            args = (envelope.get("payload") or {}).get("args") or {}
            query = args.get("query") if isinstance(args.get("query"), str) else ""
            folder_id = _stored_workspace_folder_id(context)
            candidates = await asyncio.to_thread(
                reference_candidates, str(user.id), context.chat_id, folder_id, query[:256],
            ) if folder_id else []
            return _rpc_response(envelope.get("rpcId"), {"ok": True, "value": candidates})
        if envelope is not None:
            local_mode_response = _local_agent_mode_rpc(user, envelope)
            if local_mode_response is not None:
                return local_mode_response
            if envelope.get("method") == "agentPreset.select":
                raw_payload = envelope.get("payload")
                if isinstance(raw_payload, dict):
                    requested_agent_mode = (
                        str(raw_payload.get("agentPreset") or "").strip().lower()
                    )
            office_preview = envelope.get("method") in {"officeToPdf.generation", "officeToPdf.render"}
            rejected = _validate_scoped_rpc_envelope(context, envelope, user,
                defer_file_scope=office_preview or wire_path.startswith("api/workspaceFiles/"))
            if rejected is not None:
                return rejected
            normalized_path = path.strip("/")
            if normalized_path == "api/session.attachment":
                return await _read_scoped_browser_attachment(request, user, context, envelope, wire_version)
            if normalized_path == "api/fileReferences/list":
                return await _proxy_executor_file_references(request, user, context, envelope)
            if office_preview:
                return await _proxy_office_resource(request, user, context, envelope)
            if wire_path.startswith("api/workspaceFiles/"):
                return await _proxy_workspace_resource(request, user, context, envelope)
            if normalized_path == "api/session.setPermission":
                if envelope.get("method") != "session.setPermission":
                    return _rpc_error(
                        envelope.get("rpcId"), code="bad-request",
                        message="DSH permission method does not match its path",
                        details={"issues": []},
                    )
                return await _apply_terminal_permission_change(request, user, context, envelope)
            if normalized_path == "api/session.cancel" and envelope.get("method") == "session.cancel":
                active_run = _active_dsh_run_for_context(
                    context, user, envelope["payload"]["sessionId"]
                )
                if active_run is not None:
                    cancelled = await asyncio.to_thread(
                        Agents.request_cancel, run_id=active_run.id, user_id=user.id
                    )
                    if cancelled is not None:
                        await cancel_agent_run(getattr(request.app.state, "redis", None), cancelled)
            if normalized_path == "api/commands/execute":
                if envelope.get("method") != "commands/execute":
                    return _rpc_error(
                        envelope.get("rpcId"),
                        code="bad-request",
                        message="DSH command method does not match its path",
                    )
                args = envelope["payload"]["args"]
                if (
                    isinstance(args.get("line"), str)
                    and args["line"].strip().split()[:2] in (
                        ["/permission", "read-only"],
                        ["/permission", "workspace-write"],
                        ["/permission", "danger-full-access"],
                    )
                ):
                    return await _apply_terminal_permission_change(
                        request, user, context, envelope
                    )
                if (
                    isinstance(args.get("line"), str)
                    and args["line"].strip() == "/compact"
                    and args.get("images") == []
                    and _session_value(context.session, "chat_id") is not None
                ):
                    return await _handoff_scoped_compaction(
                        request, user, context, envelope
                    )
            if normalized_path in {
                "api/llm.models",
                "api/session.create",
                "api/session.models",
            }:
                # DSH owns catalog capabilities and selection validation.
                # WangH only applies model-page visibility/display policy and
                # translates the public alias at this wire edge.
                if normalized_path == "api/session.create":
                    target = await _resolve_target(
                        request, user, context_id=context.terminal_context_id,
                        affinity_key=context.harness_session_id,
                        agent_session=context.session,
                    )
                    # Native creation installs identity, preset and permissions;
                    # it does not resolve managed model routes until selection.
                    catalog_task = asyncio.create_task(_ensure_model_catalog(
                        request, user, context, target=target,
                    ))
                    catalog_tasks.append(catalog_task)
                else:
                    target = await _ensure_model_catalog(request, user, context)
                if normalized_path == "api/session.create" and not recovered_create:
                    initial_mode_defaults = await _new_draft_mode_defaults(target, user, context)
                draft = _draft_contexts.get((str(user.id), context.chat_id))
                if (
                    normalized_path == "api/session.models"
                    and draft is not None
                    and draft.get("native_harness_session_id") == context.harness_session_id
                    and draft.get("initialized_model_id") != draft.get("model_id")
                ):
                    await _select_initial_context_model(target, request, user, context)
            if normalized_path == "api/session.selectModel":
                try:
                    envelope, selection = _normalize_session_model_selection(
                        envelope, request, user, context
                    )
                except ValueError as error:
                    return _rpc_error(envelope.get("rpcId"), code="bad-request", message=str(error), details={"issues": []})
                if selection is None:
                    payload = envelope.get("payload") or {}
                    return _rpc_error(
                        envelope.get("rpcId"),
                        code="model-unavailable",
                        message="the requested model is not available in WanglabAI model management",
                        details={
                            "provider": payload.get("provider"),
                            "model": payload.get("model"),
                        },
                    )
            normalized_envelope = _normalize_scoped_rpc_envelope(
                context, envelope, user
            )
            if normalized_path == "api/session.create":
                normalized_envelope["payload"]["webToolDefaults"] = session_web_tool_defaults()
            if normalized_path == "api/session.create" and recovered_create:
                normalized_envelope["payload"]["agentPreset"] = _wire_dsh_agent_preset(
                    _session_agent_mode(context), user
                )
            if normalized_path == "api/session.create":
                # RC1 create starts a conversation; it must never restore a
                # nonempty bound identity. Read it first, then let the normal
                # model selection below synchronously resolve the stored Agent.
                async def session_rpc(method, payload, *, rpc_id):
                    return await _target_rpc(target, method, payload, rpc_id=rpc_id)

                try:
                    ready = await ensure_dsh_session(
                        session_rpc, normalized_envelope["payload"],
                        rpc_id=str(normalized_envelope["rpcId"]),
                        allow_create=initial_draft_create or _workspace_initialization(user, context) is not None,
                        preserve_preset=True,
                    )
                except HarnessRpcError as error:
                    return _rpc_error(normalized_envelope["rpcId"],
                        code=str(error.error.get("code") or "internal"),
                        message=str(error.error.get("message") or "DSH session is unavailable"),
                        details=error.error.get("details"))
                except DshSessionIdentityError as error:
                    return _rpc_error(normalized_envelope["rpcId"], code="internal", message=str(error), details={})
                except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                    raise HTTPException(status_code=503, detail="WanglabAI conversation runtime is starting") from error
                if catalog_task is not None:
                    await catalog_task
                if not ready.created and initial_mode_defaults is None and isinstance(draft, dict):
                    await _recover_draft_create_mode(target, user, context,
                        preset_state=(ready.value["agentPreset"], ready.preset_recorded))
                try:
                    pending = _workspace_initialization(user, context)
                    initialized_model = (
                        isinstance(draft, dict)
                        and draft.get("native_harness_session_id") == context.harness_session_id
                        and draft.get("initialized_model_id")
                        == str(_session_value(context.session, "model_id") or _chat_model_id(context.chat))
                    )
                    if not initialized_model and (pending is None or not isinstance(pending["values"].get("modelSelection", {}).get("next"), dict)):
                        await _select_initial_context_model(target, request, user, context)
                    if initial_mode_defaults is not None:
                        await _apply_agent_mode_capabilities(
                            target, user, context.harness_session_id, initial_mode_defaults,
                            writing=await _is_writing_chat(user, context.chat_id),
                        )
                    if pending is not None:
                        await _restore_workspace_initialization(target, user, context, pending)
                except Exception as error:
                    log.warning("Could not select initial DSH model for chat %s: %s", context.chat_id, error)
                    return _rpc_error(normalized_envelope["rpcId"], code="model-unavailable",
                        message="WanglabAI could not select the conversation model",
                        details={"model": _session_value(context.session, "model_id")})
                _update_ephemeral_draft(str(user.id), context.chat_id,
                    native_harness_session_id=context.harness_session_id)
                if isinstance(draft, dict):
                    draft.pop("pending_mode_defaults", None)
                value = dict(ready.value)
                _project_public_agent_preset_fields(value, context)
                return _rpc_response(normalized_envelope["rpcId"], {"ok": True, "value": value})
            if (
                envelope.get("method")
                in {
                    "host.listDirectory",
                    "host.createDirectory",
                    "host.readFile",
                }
                and normalized_path == f"api/{envelope.get('method')}"
                and isinstance(normalized_envelope, dict)
            ):
                return await _proxy_executor_host_rpc(
                    request,
                    user,
                    context,
                    normalized_envelope,
                )
            forwarded_envelope = normalized_envelope
            if wire_path == "api/$events/result":
                outgoing = forwarded_envelope
            elif wire_path.startswith(("api/workspaceFiles/", "api/terminal/", "api/job/", "api/goals/", "api/session/page", "api/session/projections", "api/subagents/interruptByParent", "api/userQuestions/answer")):
                original = json.loads(await request.body())
                outgoing = original
            elif wire_path.startswith("api/directoryPicker/"):
                outgoing = {**forwarded_envelope, "method": wire_path[4:], "payload": {"args": {key: value for key, value in forwarded_envelope["payload"].items() if key != "sessionId"}}}
            else:
                outgoing = remote_request(forwarded_envelope["method"], forwarded_envelope["payload"], forwarded_envelope["rpcId"])
            request_body = json.dumps(
                outgoing,
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode("utf-8")
    if target is None:
        target = await _resolve_target(
            request,
            user,
            context_id=(
                context.terminal_context_id if context is not None else "default"
            ),
            affinity_key=(
                context.harness_session_id if context is not None else str(user.id)
            ),
            agent_session=context.session if context is not None else None,
            report_activity=wire_path.replace(".", "/") not in {
                "api/session/list", "api/session/events", "api/session/history",
                "api/session/page", "api/session/projections",
            },
        )
    session = await _get_proxy_session()
    if wire_path == "api/settings/describe":
        # Embedded preferences come from the authenticated OpenWebUI account.
        # No shared Host plugin configuration or credentials reaches this page.
        return _rpc_response(wire_envelope["rpcId"], {"ok": True, "value": {
            "namespaces": [], "writable": False, "hasDocument": False,
        }})
    # Only documents/RPCs that this proxy rewrites are decoded. Static assets
    # must retain their original compressed bytes and Content-Encoding.
    decode_upstream = not wire_path.strip("/") or path.strip("/") in {
        "api/llm.models", "api/session.create", "api/session.models", "api/session.selectModel",
        "api/agentPreset.list", "api/agentPreset.select", "api/tool.select", "api/skill.select",
        "api/session.list", "api/session.search", "api/workspace.list",
    }
    # The chat document embeds this chat's model and workspace snapshot. Both
    # depend only on the authorized context, so read them while DSH serves HTML.
    embed_task = None
    if context is not None and not wire_path.strip("/") and request.method == "GET":
        embed_task = asyncio.ensure_future(asyncio.gather(
            asyncio.to_thread(_embedded_model_metadata, request, user, context),
            asyncio.to_thread(_workspace_binding_payload, user, context),
        ))
        catalog_tasks.append(embed_task)
    try:
        upstream = await session.request(
            request.method,
            _upstream_url(target, wire_path, request.url.query),
            headers=_request_headers(request, target),
            data=(
                request_body
                if request_body is not None
                else request.stream() if request.method not in {"GET", "HEAD"} else None
            ),
            allow_redirects=False,
            auto_decompress=decode_upstream,
            **({"timeout": aiohttp.ClientTimeout(
                total=_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS, connect=12,
                sock_read=_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS,
            )}
               if initial_draft_create else {}),
        )
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        if target.direct:
            invalidate_agent_runtime_route(
                target.connection,
                user_id=user.id,
                policy_id=target.policy_id,
                context_id=target.context_id,
            )
        log.info("DSH Web upstream unavailable for user %s: %s", user.id, error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WanglabAI conversation runtime is starting",
        ) from error

    content_type = upstream.headers.get("content-type", "")
    headers = _response_headers(upstream.headers)
    if decode_upstream:
        headers = {key: value for key, value in headers.items() if key.lower() != "content-encoding"}
    if (
        upstream.status in {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}
        and target.direct
    ):
        invalidate_agent_runtime_route(
            target.connection,
            user_id=user.id,
            policy_id=target.policy_id,
            context_id=target.context_id,
        )

    if (
        context is not None
        and path.strip("/")
        in {
            "api/llm.models",
            "api/session.create",
            "api/session.models",
            "api/session.selectModel",
        }
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        if path.strip("/") == "api/llm.models":
            body = await asyncio.to_thread(_project_llm_models_response, body, request, user, context)
        elif path.strip("/") == "api/session.models":
            body = await asyncio.to_thread(_project_llm_models_response, body, request, user, context)
        else:
            requested_effort = None
            requested_image_options = None
            if isinstance(normalized_envelope, dict):
                request_payload = normalized_envelope.get("payload")
                if isinstance(request_payload, dict):
                    requested_effort = request_payload.get("reasoningEffort")
                    requested_image_options = request_payload.get("imageGeneration")
            body, persistence_error = _persist_dsh_selection_response(
                body, request, user, context, requested_effort, requested_image_options
            )
            if persistence_error is not None:
                return persistence_error
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(content=body, status_code=upstream.status, headers=headers)

    if _is_html(content_type):
        body = await upstream.read()
        upstream.release()
        try:
            html = body.decode(upstream.charset or "utf-8")
        except (LookupError, UnicodeDecodeError):
            html = body.decode("utf-8", errors="replace")
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type or "text/html; charset=utf-8"
        model_metadata, workspace = {}, None
        if context is not None:
            model_metadata, workspace = await (embed_task or asyncio.gather(
                asyncio.to_thread(_embedded_model_metadata, request, user, context),
                asyncio.to_thread(_workspace_binding_payload, user, context),
            ))
            workspace = {
                **workspace,
                "modelDirectoryCacheKey": model_metadata.get("cache_key"),
                "modelDirectoryRevision": model_metadata.get("cache_revision"),
            }
        return Response(
            content=rewrite_dsh_html(
                html,
                (
                    _scoped_base_path(context.chat_id)
                    if context is not None
                    else DSH_WEB_BASE_PATH
                ),
                static_base_path=DSH_STATIC_BASE_PATH,
                session_id=context.harness_session_id if context is not None else None,
                storage_namespace=(
                    context.storage_namespace if context is not None else None
                ),
                embedded=context is not None,
                access_session_ids=sorted(_dsh_allowed_session_ids(context)) if context is not None else None,
                workspace_root=context.workspace_root if context is not None else None,
                model_icon_url=model_metadata.get("icon_url"),
                model_identity=model_metadata.get("identity"),
                model_description=model_metadata.get("description"),
                conversation_heading=model_metadata.get("conversation_heading"),
                model_icon_urls=model_metadata.get("icon_urls"),
                model_icon_by_id=model_metadata.get("icon_by_id"),
                model_directory_cache_key=model_metadata.get("cache_key"),
                model_directory_revision=model_metadata.get("cache_revision"),
                chat_title=(
                    str(_chat_value(context.chat, "title") or "")
                    if context is not None
                    else None
                ),
                workspace=workspace,
            ),
            status_code=upstream.status,
            headers=headers,
        )

    # DSH records the selection in its own event log. Mirror the committed
    # result into WangH's AgentSession so a later run/reconnect composes the
    # same preset even when the native host is replaced or cold-started. The
    # browser sees the WangH alias while durable state keeps the native id.
    if (
        context is not None
        and path.strip("/") == "api/agentPreset.select"
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        try:
            envelope = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            envelope = None
        if isinstance(envelope, dict):
            result = envelope.get("result")
            value = result.get("value") if isinstance(result, dict) else None
            selected = value if isinstance(value, str) else value.get("agentPreset") if isinstance(value, dict) else None
            if (
                isinstance(result, dict)
                and result.get("ok") is True
                and isinstance(selected, str)
            ):
                try:
                    requested_mode = requested_agent_mode or selected
                    mode_id, mode = _agent_mode(user, requested_mode)
                    selected_wire = normalize_dsh_agent_preset(selected)
                    if selected_wire != mode["base"]:
                        raise ValueError("DSH selected a different base composition")
                    # Built-in mode changes retain native session choices.
                    # Personal capability defaults apply only at creation;
                    # selecting a custom mode explicitly applies its template.
                    if mode_id not in DSH_WIRE_AGENT_PRESETS:
                        await _apply_agent_mode_capabilities(target, user, context.harness_session_id, mode_id)
                    session_id = str(_session_value(context.session, "id") or "")
                    if session_id:
                        persisted = Agents.set_session_agent_preset(
                            session_id=session_id,
                            user_id=str(_session_value(context.session, "user_id", "")),
                            agent_preset=selected_wire,
                            agent_mode=mode_id,
                        )
                    else:
                        persisted = _update_ephemeral_draft(
                            str(user.id),
                            context.chat_id,
                            agent_preset=selected_wire,
                            agent_mode=mode_id,
                        )
                    if not persisted:
                        return _rpc_error(
                            envelope.get("rpcId"),
                            code="session-not-found",
                            message="the WangH session is no longer available",
                            details={"sessionId": context.harness_session_id},
                        )
                    value = mode_id if isinstance(value, str) else {**value, "agentPreset": mode_id}
                    result = dict(result)
                    result["value"] = value
                    envelope = dict(envelope)
                    envelope["result"] = result
                    body = json.dumps(
                        envelope, ensure_ascii=True, separators=(",", ":")
                    ).encode("utf-8")
                except ValueError as error:
                    return _rpc_error(
                        envelope.get("rpcId"),
                        code="agent-preset-not-found",
                        message=str(error),
                        details={"agentPreset": selected},
                    )
                except Exception:
                    log.exception(
                        "Could not persist DSH agent preset for chat %s",
                        context.chat_id,
                    )
                    return _rpc_error(
                        envelope.get("rpcId"),
                        code="internal",
                        message="WangH could not persist the selected agent preset",
                        details={"sessionId": context.harness_session_id},
                    )
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(content=body, status_code=upstream.status, headers=headers)

    if (
        path.strip("/") == "api/agentPreset.list"
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        rewritten = _rewrite_agent_preset_roster(body, user)
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(
            content=rewritten if rewritten is not None else body,
            status_code=upstream.status,
            headers=headers,
        )

    if (
        context is not None
        and path.strip("/") in {"api/skill.select", "api/tool.select"}
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            decoded = None
        result = decoded.get("result") if isinstance(decoded, dict) else None
        value = result.get("value") if isinstance(result, dict) else None
        domain = "skills" if path.strip("/") == "api/skill.select" else "tools"
        selected = value.get(domain) if isinstance(value, dict) else None
        if (
            isinstance(result, dict)
            and result.get("ok") is True
            and isinstance(selected, list)
        ):
            try:
                await asyncio.to_thread(
                    _save_agent_mode_selection,
                    user,
                    context,
                    domain,
                    [str(item) for item in selected],
                )
            except Exception:
                log.exception("Could not persist custom mode %s selection", domain)
                return _rpc_error(
                    decoded.get("rpcId") if isinstance(decoded, dict) else None,
                    code="internal",
                    message="WangH could not save the custom mode configuration",
                    details={},
                )
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(content=body, status_code=upstream.status, headers=headers)

    if (
        context is not None
        and path.strip("/")
        in {"api/session.list", "api/session.search", "api/workspace.list"}
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        filtered = _filter_scoped_json_response(path, body, context)
        if filtered is not None:
            await asyncio.to_thread(_project_native_model_wire, filtered, request, user, context)
            _project_public_agent_preset_fields(filtered, context)
            body = json.dumps(filtered, ensure_ascii=True, separators=(",", ":")).encode()
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(
            content=body,
            status_code=upstream.status,
            headers=headers,
        )

    if (
        context is not None
        and path.strip("/") == "api/session.fork"
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        if path.strip("/") == "api/session.fork":
            independent, copy_error = await _copy_branch_workspace(request, user, context, body)
            if copy_error is not None:
                return copy_error
            persistence_error = await asyncio.to_thread(
                _persist_forked_chat, body, context, user, target, independent
            )
            if persistence_error is not None:
                return persistence_error
        _remember_scoped_rpc_response(path, body, context)
        rewritten = _rewrite_public_agent_preset_fields(body, context)
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(
            content=rewritten if rewritten is not None else body,
            status_code=upstream.status,
            headers=headers,
        )

    if (
        context is not None
        and path.strip("/") == "api/host.pickDirectory"
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        try:
            envelope = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            envelope = None
        if isinstance(envelope, dict):
            result = envelope.get("result")
            value = result.get("value") if isinstance(result, dict) else None
            picked = value.get("path") if isinstance(value, dict) else None
            if (
                isinstance(picked, str)
                and picked
                and not _workspace_path_is_scoped(context, picked)
            ):
                return _rpc_error(
                    envelope.get("rpcId"),
                    code="workspace-forbidden",
                    message="directory selection is restricted to this WanglabAI project",
                    details={"path": picked},
                )
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(content=body, status_code=upstream.status, headers=headers)

    if (
        context is not None
        and path.strip("/").startswith("api/session.")
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    ):
        body = await upstream.read()
        upstream.release()
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            decoded = None
        if decoded is not None:
            if _may_carry_model_selection(body):
                await asyncio.to_thread(_project_native_model_wire, decoded, request, user, context)
            _project_public_agent_preset_fields(decoded, context)
            method = path.strip("/")
            result = decoded.get("result") if isinstance(decoded, dict) else None
            value = result.get("value") if isinstance(result, dict) and result.get("ok") is True else None
            if method == "api/session.projections" and isinstance(value, dict):
                _remember_dsh_subagent_catalog(context, envelope["payload"]["sessionId"],
                    value.get("values", {}).get("subagentCatalog"))
            if method in {"api/session.history", "api/session.page", "api/session.events"} and isinstance(value, dict):
                address = envelope["payload"]["address"]
                is_subagent = address["kind"] == "subagent"
                if method == "api/session.history":
                    session_id = address["childSessionId"] if is_subagent else address["sessionId"]
                    _remember_dsh_subagent_catalog(context, session_id,
                        value.get("projections", {}).get("values", {}).get("subagentCatalog"))
                if is_subagent:
                    key = "events" if method == "api/session.history" else "records"
                    value[key] = [subagent_public_record(record) for record in value[key]]
            if path.strip("/") == "api/session.projections" and wire_version == LEGACY_DSH_WIRE:
                result = decoded.get("result") if isinstance(decoded, dict) else None
                if isinstance(result, dict) and result.get("ok") is True:
                    try:
                        result["value"] = legacy_projection_baseline(result.get("value"))
                    except ValueError as error:
                        return _rpc_error(decoded.get("rpcId"), code="session/migration-required",
                            message=str(error), details={"sessionId": envelope["payload"]["sessionId"]})
            body = json.dumps(decoded, ensure_ascii=True, separators=(",", ":")).encode()
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Type"] = content_type
        return Response(
            content=body,
            status_code=upstream.status,
            headers=headers,
        )

    static_cache_control = _static_cache_control(path, upstream.status, content_type, request.url.query)
    if static_cache_control is not None:
        headers["Cache-Control"] = static_cache_control
    elif _is_private_path(path, content_type):
        headers["Cache-Control"] = "private, no-store"
    return StreamingResponse(
        upstream.content.iter_chunked(64 * 1024),
        status_code=upstream.status,
        headers=headers,
        background=BackgroundTask(_release_response, upstream),
    )


async def _proxy_dsh_static_path(
    request: Request,
    user,
    root: str,
    path: str = "",
) -> Response:
    """Proxy one authenticated, chat-neutral DSH static resource."""

    suffix = path.strip("/")
    if root == "plugins" and not _is_static_resource_path(f"plugins/{suffix}", request.url.query):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="DSH static resource not found",
        )
    upstream_path = f"{root}/{suffix}"
    return await _proxy_http(request, upstream_path, user)


@router.api_route("/assets", methods=["GET", "HEAD"])
@router.api_route("/assets/", methods=["GET", "HEAD"])
@router.api_route("/assets/{path:path}", methods=["GET", "HEAD"])
async def dsh_web_static_asset_proxy(
    request: Request,
    path: str = "",
    user=Depends(get_verified_user),
) -> Response:
    return await _proxy_dsh_static_path(request, user, "assets", path)


@router.api_route("/plugins", methods=["GET", "HEAD"])
@router.api_route("/plugins/", methods=["GET", "HEAD"])
@router.api_route("/plugins/{path:path}", methods=["GET", "HEAD"])
async def dsh_web_static_plugin_proxy(
    request: Request,
    path: str = "",
    user=Depends(get_verified_user),
) -> Response:
    return await _proxy_dsh_static_path(request, user, "plugins", path)


@router.api_route("/manifest.webmanifest", methods=["GET", "HEAD"])
@router.api_route("/favicon.svg", methods=["GET", "HEAD"])
@router.api_route("/favicon.ico", methods=["GET", "HEAD"])
@router.api_route("/apple-touch-icon.png", methods=["GET", "HEAD"])
async def dsh_web_static_document_proxy(
    request: Request,
    user=Depends(get_verified_user),
) -> Response:
    return await _proxy_http(request, request.url.path.rsplit("/", 1)[-1], user)


@router.get("/modes")
async def get_dsh_agent_modes(user=Depends(get_verified_user)) -> dict:
    document = _agent_mode_document(user)
    items = [{"id": "minimal", "name": "Chat"}, {"id": "standard", "name": "Work"}]
    items.extend(
        {"id": mode_id, "name": str(mode.get("name") or mode_id)}
        for mode_id, mode in document["items"].items()
        if isinstance(mode, dict)
        and _AGENT_MODE_ID.fullmatch(mode_id)
        and mode.get("base") in DSH_WIRE_AGENT_PRESETS
    )
    return {
        "items": items,
        "default": document["default"],
        "default_permission": document["default_permission"],
        "capability_defaults": _mode_capability_defaults(document),
    }


class DshDefaultModeForm(BaseModel):
    mode: str = Field(min_length=1, max_length=80)


@router.put("/modes/default")
async def set_dsh_default_agent_mode(
    form: DshDefaultModeForm, user=Depends(get_verified_user)
) -> dict:
    try:
        mode = await asyncio.to_thread(_set_default_agent_mode, user, form.mode)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"default": mode}


class DshDefaultPermissionForm(BaseModel):
    preset: Literal["read-only", "workspace-write", "danger-full-access"]


@router.put("/modes/default-permission")
async def set_dsh_default_terminal_permission(
    form: DshDefaultPermissionForm, user=Depends(get_verified_user)
) -> dict:
    preset = await asyncio.to_thread(_set_default_terminal_permission, user, form.preset)
    return {"default_permission": preset}


class DshDefaultCapabilityForm(BaseModel):
    mode: Literal["minimal", "standard"]
    capability: Literal["fetch", "image", "professional_search", "subagents", "workflow", "goal"]
    enabled: bool = Field(strict=True)


@router.put("/modes/capabilities")
async def set_dsh_default_mode_capability(
    form: DshDefaultCapabilityForm, user=Depends(get_verified_user)
) -> dict:
    try:
        defaults = await asyncio.to_thread(
            _set_default_mode_capability, user, form.mode, form.capability, form.enabled
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"capability_defaults": defaults}


async def _embedded_workspace_binding(
    request: Request,
    user,
    context: DshChatContext,
) -> dict[str, object]:
    workspace, model_metadata = await asyncio.gather(
        asyncio.to_thread(_workspace_binding_payload, user, context),
        asyncio.to_thread(_embedded_model_directory_scope, request, user),
    )
    return {
        **workspace,
        "modelDirectoryCacheKey": model_metadata.get("cache_key"),
        "modelDirectoryRevision": model_metadata.get("cache_revision"),
    }


@router.get("/chats/{chat_id}/_wangh/workspace")
async def dsh_chat_workspace(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict[str, object]:
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    _validate_dsh_recovery_binding(
        request, context.harness_session_id, context.workspace_root, _session_agent_mode(context),
        (_session_value(context.session, "context_state", {}) or {}).get("image_options"),
    )
    # A browser draft has no persisted chat or native session until admission.
    return await _embedded_workspace_binding(request, user, context)


class DshEditModelSelection(BaseModel):
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    reasoning_effort: Optional[str] = Field(default=None, alias="reasoningEffort", min_length=1)
    image_generation: Optional[dict] = Field(default=None, alias="imageGeneration")


class DshEditToolSelection(BaseModel):
    tools: list[str]
    subagents_enabled: Optional[bool] = Field(default=None, alias="subagentsEnabled", strict=True)
    web_tool_overrides: Optional[dict[Literal["fetch", "search"], StrictBool]] = Field(
        default=None, alias="webToolOverrides"
    )


class DshEditSkillSelection(BaseModel):
    skills: list[str]


class DshMessageEdit(BaseModel):
    session_id: str = Field(alias="sessionId", min_length=1)
    before_seq: int = Field(alias="beforeSeq", ge=0, strict=True)
    request_id: str = Field(alias="requestId", min_length=1, max_length=128)
    content: list[dict]
    client_time_zone: Optional[str] = Field(default=None, alias="clientTimeZone")
    selection: Optional[DshEditModelSelection] = None
    enabled_tools: Optional[DshEditToolSelection] = Field(default=None, alias="enabledTools")
    enabled_skills: Optional[DshEditSkillSelection] = Field(default=None, alias="enabledSkills")


def _owned_edit_image_original(user, context, rpc_id, index, reference):
    """Resolve server-recorded admission sources, never a browser path or file id."""
    from open_webui.internal.db import get_db
    from open_webui.models.files import File as FileRecord, FileModel
    from open_webui.utils.agent_runtime import load_agent_run_payload

    source_key = _prompt_image_source(context.chat_id, context.harness_session_id, rpc_id, index)
    with get_db() as db:
        rows = db.query(FileRecord).filter(
            FileRecord.user_id == str(user.id),
            FileRecord.meta["data"]["native_prompt_image_sources"][source_key].as_boolean().is_(True),
        ).all()
        records = [FileModel.model_validate(row) for row in rows]
    if not records:
        with get_db() as db:
            rows = db.query(FileRecord).filter(
                FileRecord.user_id == str(user.id),
                FileRecord.meta["data"]["native_session_id"].as_string() == context.harness_session_id,
                FileRecord.meta["data"]["native_image_ref"]["attachmentId"].as_string() == reference.get("attachmentId"),
            ).all()
            records = [FileModel.model_validate(row) for row in rows
                if (row.meta.get("data") or {}).get("native_image_ref") == reference]
    if not records:
        # Earlier deployments kept the exact admission input in this run, but
        # did not yet bind normalized references to their upload originals.
        run_id = _session_value(context.session, "current_run_id")
        run = Agents.get_run(run_id, user_id=user.id) if run_id else None
        if run is None or run.chat_id != context.chat_id or run.harness_session_id != context.harness_session_id:
            return None
        try:
            payload = load_agent_run_payload(run.id)
        except ValueError:
            return None
        native = payload.get("form_data", {}).get("dsh_prompt", {})
        session_id = payload.get("metadata", {}).get("harness_session_id")
        if native.get("requestId") != rpc_id or not isinstance(session_id, str):
            return None
        originals = [part for part in native.get("content", []) if part.get("type") == "image"]
        if index >= len(originals):
            return None
        part = originals[index]
        try:
            identity = _prompt_image_identity(user.id, session_id, part,
                base64.b64decode(part["data"], validate=True))
        except (KeyError, ValueError, HTTPException):
            return None
        with get_db() as db:
            rows = db.query(FileRecord).filter(
                FileRecord.user_id == str(user.id),
                FileRecord.meta["data"]["native_prompt_image_identity"].as_string() == identity,
            ).all()
            records = [FileModel.model_validate(row) for row in rows]
    if len(records) != 1 or records[0].filename != reference.get("name"):
        return None
    record = records[0]
    media_type = (record.meta or {}).get("content_type")
    if media_type not in _DSH_IMAGE_MEDIA_TYPES:
        return None
    try:
        with open(record.path, "rb") as source:
            data = source.read(_DSH_MAX_IMAGE_BYTES + 1)
    except OSError:
        return None
    if len(data) != (record.meta or {}).get("size") or len(data) > _DSH_MAX_IMAGE_BYTES:
        return None
    return record.id, {"type": "image", "mediaType": media_type,
        "name": record.filename, "data": base64.b64encode(data).decode("ascii")}


async def _read_scoped_browser_attachment(request, user, context, envelope, wire_version):
    """Resolve an image only from the history this browser is allowed to read."""
    payload = envelope["payload"]
    requested = payload.get("attachment")
    if wire_version == LEGACY_DSH_WIRE and requested is None:
        attachment_id = payload.get("attachmentId")
    else:
        attachment_id = requested.get("attachmentId") if isinstance(requested, dict) else None
    if not isinstance(attachment_id, str) or not attachment_id:
        return _rpc_error(envelope.get("rpcId"), code="session/attachment-invalid",
            message="A complete image reference is required", details={"reason": "INVALID_REFERENCE"})
    target = await _resolve_target(request, user, context_id=context.terminal_context_id,
        affinity_key=context.harness_session_id, agent_session=context.session)
    session_id = payload["sessionId"]
    subagent = _dsh_subagent_addresses(context).get(session_id)
    address = {"kind": "session", "sessionId": session_id}
    if subagent is not None:
        parent_id, mode = subagent
        address = {"kind": "subagent", "parentSessionId": parent_id, "childSessionId": session_id, "mode": mode}
    before_seq = None
    reference = None
    while reference is None:
        page = await _target_rpc(target, "session.history", {
            "address": address, "maxMessages": 500,
            **({"beforeSeq": before_seq} if before_seq is not None else {}),
        }, rpc_id=f"browser-image-history:{uuid.uuid4().hex}")
        entries = page.get("events", [])
        sequences = []
        for entry in entries:
            event = entry.get("event") if isinstance(entry, dict) else None
            if not isinstance(event, dict):
                continue
            if type(event.get("seq")) is int:
                sequences.append(event["seq"])
            if subagent is not None:
                event = subagent_public_record(entry)["event"]
            pending = [event.get("data")]
            while pending:
                part = pending.pop()
                if isinstance(part, dict):
                    image = part.get("attachment") if part.get("type") == "image" else None
                    if isinstance(image, dict) and image.get("attachmentId") == attachment_id:
                        reference = image
                        break
                    pending.extend(value for value in part.values() if isinstance(value, (dict, list)))
                elif isinstance(part, list):
                    pending.extend(part)
            if reference is not None:
                break
        if reference is not None or not page.get("hasMore") or not sequences:
            break
        next_before = min(sequences)
        if before_seq is not None and next_before >= before_seq:
            break
        before_seq = next_before
    identity = ("attachmentId", "mediaType", "bytes", "width", "height")
    if reference is None or (requested is not None and (
        not isinstance(requested, dict) or any(requested.get(key) != reference.get(key) for key in identity)
    )):
        return _rpc_error(envelope.get("rpcId"), code="session/attachment-invalid",
            message="The image is not referenced by this conversation", details={"reason": "INVALID_REFERENCE"})
    value = await _target_rpc(target, "session.attachment", {
        "sessionId": session_id, "attachment": reference,
    }, rpc_id=f"browser-image-read:{uuid.uuid4().hex}")
    return _rpc_response(envelope.get("rpcId"), {"ok": True, "value": value})


async def _retained_edit_images(request, user, context, before_seq, content):
    """Keep authorized image originals across native normalization and forks."""
    parts = [part for part in content if part.get("type") == "image"]
    if not parts:
        return content, {}
    references = any("attachment" in part for part in parts)
    if len(parts) > MAX_COMPOSER_FILES or any(
        "attachment" in part and (set(part) != {"type", "attachment"} or not isinstance(part["attachment"], dict))
        for part in parts
    ):
        raise HTTPException(400, "Invalid edited image")
    target = await _resolve_target(request, user, context_id=context.terminal_context_id,
        affinity_key=context.harness_session_id, agent_session=context.session)
    try:
        history = await _target_rpc(target, "session.history", {
            "sessionId": context.harness_session_id, "beforeSeq": before_seq + 1, "maxMessages": 1,
        }, rpc_id=f"image-edit-source:{uuid.uuid4().hex}")
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
        if not references:
            return content, {}
        raise HTTPException(503, "The edited image is temporarily unavailable") from error
    source = next((entry.get("event", {}) for entry in history.get("events", [])
        if entry.get("event", {}).get("seq") == before_seq
        and entry.get("event", {}).get("type") == "user/message"
        and entry.get("event", {}).get("data", {}).get("source", {}).get("kind") == "user"), {})
    data = source.get("data", {})
    rpc_id = data.get("source", {}).get("rpcId")
    images = [(index, part["attachment"]) for index, part in enumerate(
        part for part in data.get("content", []) if part.get("type") == "image")]
    output, retained, used = [], {}, set()
    image_index = 0
    for part in content:
        if part.get("type") != "image":
            output.append(part)
            continue
        matched = None
        for index, ref in images:
            if index in used:
                continue
            if "attachment" in part:
                same = json.dumps(part["attachment"], sort_keys=True) == json.dumps(ref, sort_keys=True)
            else:
                # Old clients still send the authenticated normalized bytes.
                try:
                    raw = base64.b64decode(part.get("data", ""), validate=True)
                    same = (ref.get("attachmentId") == "sha256:" + hashlib.sha256(raw).hexdigest()
                        and ref.get("bytes") == len(raw) and ref.get("mediaType") == part.get("mediaType")
                        and ref.get("name") == part.get("name"))
                except (ValueError, TypeError):
                    same = False
            if same:
                matched = index, ref
                used.add(index)
                break
        if matched is None:
            if "attachment" in part:
                raise HTTPException(403, "Edited image is not referenced by this message")
            output.append(part)
        else:
            index, ref = matched
            original = await asyncio.to_thread(_owned_edit_image_original, user, context, rpc_id, index, ref) if rpc_id else None
            if original is not None:
                file_id, image = original
                output.append(image)
                retained[image_index] = file_id
            elif "attachment" not in part:
                output.append(part)
            else:
                # Historical images without an owned original retain normal
                # authenticated attachment behavior, including openwebui ids.
                try:
                    result = await _target_rpc(target, "session.attachment", {
                        "sessionId": context.harness_session_id, "attachment": ref,
                    }, rpc_id=f"image-edit-fallback:{uuid.uuid4().hex}")
                except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
                    raise HTTPException(503, "The edited image is temporarily unavailable") from error
                actual = result.get("attachment")
                if not isinstance(actual, dict) or any(actual.get(key) != ref.get(key)
                    for key in ("attachmentId", "mediaType", "bytes", "width", "height")):
                    raise HTTPException(403, "Edited image reference changed")
                try:
                    raw = base64.b64decode(result["data"], validate=True)
                except (KeyError, TypeError, ValueError) as error:
                    raise HTTPException(502, "Edited image data is invalid") from error
                if len(raw) != ref["bytes"] or (ref["attachmentId"].startswith("sha256:")
                    and "sha256:" + hashlib.sha256(raw).hexdigest() != ref["attachmentId"]):
                    raise HTTPException(502, "Edited image data changed")
                output.append({"type": "image", "mediaType": ref["mediaType"], "data": result["data"],
                    **({"name": ref["name"]} if "name" in ref else {})})
        image_index += 1
    return output, retained


async def _retained_edit_content(user, content: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    """Resolve edited file cards to owned originals without uploading new copies."""
    from open_webui.utils.dsh_file_attachments import lookup_owned_native_attachment_refs, native_file_reference

    file_parts = [part for part in content if part.get("type") == "file"]
    if not file_parts:
        return content, {}
    if len(file_parts) > MAX_COMPOSER_FILES or any(
        set(part) != {"type", "attachment"} for part in file_parts
    ):
        raise HTTPException(400, "Invalid edited attachment")
    references = [native_file_reference(part["attachment"]) for part in file_parts]
    if any(ref is None for ref in references):
        raise HTTPException(400, "Invalid edited attachment")
    resolved = await asyncio.to_thread(lookup_owned_native_attachment_refs, str(user.id), references)
    by_reference = {}
    for record, ref in resolved:
        by_reference.setdefault((ref["attachmentId"], ref["name"], ref["bytes"]), (record, ref))
    if any((ref["attachmentId"], ref["name"], ref["bytes"]) not in by_reference for ref in references):
        raise HTTPException(403, "Edited attachment is unavailable")
    output, retained = [], {}
    files = iter(references)
    for part in content:
        if part.get("type") != "file":
            output.append(part)
            continue
        original = next(files)
        record, ref = by_reference[(original["attachmentId"], original["name"], original["bytes"])]
        receipt_id = f"wangh-edit:{len(retained)}:{record.id}"
        output.append({"type": "file", "receiptId": receipt_id})
        retained[receipt_id] = {"file_id": record.id, "attachment": ref}
    return output, retained


async def _commit_retained_edit_files(request, user, context, content, retained):
    """Reuse each original's workspace destination and keep its native file card."""
    from open_webui.routers.dsh_attachments import commit_attachment

    output = []
    for part in content:
        output.append(part)
        if part["type"] != "file":
            continue
        file = retained.get(part["receiptId"])
        if file is None:
            raise HTTPException(403, "Edited attachment is unavailable")
        committed = await commit_attachment(request, context.chat_id, file["file_id"], user)
        path = committed.get("absolute_path") or committed["path"]
        output.append({"type": "text", "text": "\n<wangh-workspace-file>" + json.dumps(
            {"name": file["attachment"]["name"], "path": path}, ensure_ascii=False, separators=(",", ":"),
        ) + "</wangh-workspace-file>\n"})
    return output


@router.post("/chats/{chat_id}/_wangh/edit", response_model=None)
async def edit_dsh_chat_message(
    request: Request,
    chat_id: str,
    form: DshMessageEdit,
    user=Depends(get_verified_user),
) -> Response | dict:
    """Replace a turn through the native fork path while retaining its chat binding."""
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    if form.session_id != context.harness_session_id:
        return _rpc_error(
            form.request_id,
            code="session-not-found",
            message="The conversation has changed; reopen the message",
            details={"sessionId": form.session_id},
        )
    session = await asyncio.to_thread(
        Agents.get_session_by_harness_id, form.session_id, str(user.id)
    )
    run = (
        await asyncio.to_thread(Agents.get_run, session.current_run_id, user_id=user.id)
        if session is not None and session.current_run_id
        else None
    )
    # The final native response can be visible before dispatcher cleanup releases
    # the run. The current turn/end also precedes the late-prompt grace period
    # and final response receipt. Either allows a bounded wait, never admission
    # until the run itself is terminal (including any queued follow-up turns).
    finishing = False
    if run is not None and run.status in ACTIVE_RUN_STATUSES:
        finishing = run.cancel_requested
        if not finishing:
            finishing = await asyncio.to_thread(
                Agents.get_event_by_dedupe_key,
                run.id,
                "response:completed",
                user_id=user.id,
            ) is not None
            if not finishing:
                finishing = await asyncio.to_thread(
                    Agents.current_turn_has_ended, run.id, user_id=user.id
                )
            # The initial read may itself have raced the final transaction.
            run = await asyncio.to_thread(Agents.get_run, run.id, user_id=user.id)
    stop_deadline = asyncio.get_running_loop().time() + 5.0
    while run is not None and run.status in ACTIVE_RUN_STATUSES and finishing:
        if await request.is_disconnected():
            return Response(status_code=499)
        if asyncio.get_running_loop().time() >= stop_deadline:
            break
        await wait_for_agent_event(run.id, timeout=0.25)
        run = await asyncio.to_thread(Agents.get_run, run.id, user_id=user.id)
    if run is not None and run.status in ACTIVE_RUN_STATUSES:
        return _rpc_error(
            form.request_id,
            code="agent-busy",
            message="Wait for this response to finish before editing",
            details={},
        )
    try:
        content, retained_files = await _retained_edit_content(user, form.content)
        content, retained_images = await _retained_edit_images(
            request, user, context, form.before_seq, content
        )
    except (HTTPException, ValueError) as error:
        return _rpc_error(
            form.request_id, code="session/attachment-invalid",
            message=str(error.detail) if isinstance(error, HTTPException) else str(error),
            details={"reason": "FILE_NOT_STAGED"},
        )
    capabilities = {
        key: value.model_dump(by_alias=True, exclude_none=True)
        for key, value in (("enabledTools", form.enabled_tools), ("enabledSkills", form.enabled_skills))
        if value is not None
    }
    response = await _handoff_scoped_prompt(
        request,
        user,
        context,
        {
            "type": "client-request",
            "rpcId": form.request_id,
            "method": "session.prompt",
            "payload": {
                "requestId": form.request_id,
                "sessionId": form.session_id,
                "content": content,
                "mode": "queue",
                **({"clientTimeZone": form.client_time_zone} if form.client_time_zone else {}),
            },
        },
        edit_before_seq=form.before_seq,
        **({"edit_selection": form.selection.model_dump(by_alias=True, exclude_none=True)} if form.selection is not None else {}),
        **({"edit_capabilities": capabilities} if capabilities else {}),
        **({"retained_files": retained_files} if retained_files else {}),
        **({"retained_images": retained_images} if retained_images else {}),
    )
    if response.status_code != 200:
        return response
    envelope = json.loads(response.body)
    if envelope["result"]["ok"] is not True:
        return response
    updated = _resolve_chat_context(user, chat_id)
    _remember_dsh_session(context, updated.harness_session_id)
    for index, file_id in retained_images.items():
        try:
            await asyncio.to_thread(_bind_prompt_image_source, user.id, file_id,
                _prompt_image_source(chat_id, updated.harness_session_id, form.request_id, index))
        except Exception:
            # Admission already succeeded. A missing alias uses authorized recovery.
            log.warning("Could not bind image source after accepted edit for chat %s", chat_id, exc_info=True)
    return {**envelope, "workspace": _workspace_binding_payload(user, updated)}


@router.post("/chats/{chat_id}/_wangh/workspace/office/upload")
@router.post("/chats/{chat_id}/_wangh/workspace/upload")
@router.post("/chats/{chat_id}/_wangh/workspace/create")
async def upload_dsh_chat_workspace_file(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict:
    """Stream one browser file into the selected conversation directory."""

    context = await _resolve_scoped_surface_context(request, user, chat_id)
    uploaded = await _upload_dsh_workspace_file(request, user, context)
    if uploaded.get("etag"):
        return JSONResponse(uploaded, headers={"ETag": uploaded["etag"]})
    return uploaded


def _dsh_file_scope(user, context):
    raw_project_id = _session_value(context.session, "project_id")
    project_id = int(raw_project_id) if raw_project_id is not None else None
    project = (
        Projects.get_project_by_id(project_id, str(user.id))
        if project_id is not None
        else None
    )
    if project_id is not None and project is None:
        raise HTTPException(status_code=404, detail="WanglabAI project not found")
    state = _session_value(context.session, "context_state", {}) or {}
    root = (conversation_workspace_path(None, str(user.id), context.chat_id)
        if state.get("workspace_folder_selected") is True and _stored_workspace_folder_id(context) is None
        else context.workspace_root)
    return WorkspaceScope(
        user_id=str(user.id),
        project_id=project_id,
        project=project,
        root=(
            project_workspace_path(project_id)
            if project_id is not None
            else root
        ),
    )


@router.get("/chats/{chat_id}/_wangh/workspace/storage")
async def dsh_workspace_storage(request: Request, chat_id: str, user=Depends(get_verified_user)):
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    scope = await _current_folder_file_scope(user, context)
    return await _storage(request, user, scope or _dsh_file_scope(user, context))


@router.get("/chats/{chat_id}/_wangh/workspace/subdirectories")
@router.post("/chats/{chat_id}/_wangh/workspace/subdirectories")
async def dsh_workspace_subdirectories(request: Request, chat_id: str, user=Depends(get_verified_user)):
    """Directories inside each Folder's workspace that are not yet Folders themselves."""
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    changed = False
    folders = await asyncio.to_thread(Folders.get_folders_by_user_id, str(user.id)) or []
    bindings = folder_workspace_bindings(folders)
    catalog = _workspace_folder_catalog(folders, bindings)
    roots = {folder_id: binding.root for folder_id, binding in bindings.items()}
    if not roots:
        return {"directories": [], "folders": catalog, "changed": changed}
    taken = set(roots.values())
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
    terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
    limit = asyncio.Semaphore(8)

    async def read(root: str):
        async with limit:
            code, body = await _terminal_http(target, "GET", "files/list", terminal_id, query={"directory": root})
        return root, (_terminal_json_object(body) or {}) if code < 400 else {}

    listings = {}
    paths = list(dict.fromkeys(roots.values()))
    for start in range(0, len(paths), 256):
        batch = paths[start:start + 256]
        code, body = await _terminal_http(target, "POST", "files/list/batch", terminal_id, payload={"directories": batch})
        values = (_terminal_json_object(body) or {}).get("directories") if code < 400 else None
        if isinstance(values, dict) and all(isinstance(values.get(path), dict) for path in batch):
            listings.update(values)
        else:
            # Retained executors may predate batching. A failed root must also
            # not hide the other roots that the individual reader can list.
            listings.update(await asyncio.gather(*(read(path) for path in batch)))
    found = [
        {"parentId": folder_id, "name": entry["name"]}
        for folder_id, root in roots.items()
        for entry in listings.get(root, {}).get("entries", [])
        if isinstance(entry, dict) and entry.get("type") == "directory"
        and _workspace_name_is_safe(entry.get("name")) and not entry["name"].startswith(".")
        and entry["name"] not in PRIVATE_WORKSPACE_DIRECTORIES
        and os.path.join(root, entry["name"]) not in taken
    ]
    return {"directories": found, "folders": catalog, "changed": changed}


@router.post("/chats/{chat_id}/_wangh/workspace/mkdir")
async def dsh_workspace_mkdir(request: Request, chat_id: str, user=Depends(get_verified_user)):
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "Directory request is required")
    folder_scope = await _current_folder_file_scope(user, context)
    resource = await _resolved_folder_resource_path(request, context, user, folder_scope, body.get("path"), list_root=True)
    if resource is not None and resource.history:
        raise HTTPException(409, "Historical workspace files are read-only")
    parent = resource.path if resource is not None else None
    name = body.get("name")
    if parent is None or not isinstance(name, str) or not name or len(name) > 4096 or name.startswith(("/", "\\")):
        raise HTTPException(400, "Invalid directory path")
    segments = name.replace("\\", "/").split("/")
    if any(not _workspace_name_is_safe(part) for part in segments):
        raise HTTPException(400, "Invalid directory path")
    path = os.path.normpath(os.path.join(parent, *segments))
    if not path.startswith(f"{resource.scope.root}/"):
        raise HTTPException(400, "Invalid directory path")
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
    terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
    code, result = await _terminal_http(target, "POST", "files/mkdir", terminal_id, payload={"path": path})
    if code >= 400:
        raise HTTPException(code if code < 500 else 502, _terminal_failure(result, "Directory creation failed"))
    scope = resource.scope if folder_scope is not None else _dsh_file_scope(user, context)
    if scope.project_id is not None:
        StorageLedger.record_file(
            user_id=scope.user_id,
            workspace_id=scope.storage_id,
            path=scope.ledger_path(scope.relative_path(path)),
            size_bytes=0,
            object_type="directory",
            metadata={"source": "web.mkdir"},
        )
    _invalidate_workspace_listing(user, context)
    return {"path": path}


async def _upload_dsh_workspace_file(
    request: Request, user, context: DshChatContext
) -> dict:
    """Upload into an authorized, captured chat directory."""
    context = await _current_draft_workspace_context(user, context)
    folder_scope = await _current_folder_file_scope(user, context)
    resource = _folder_resource_path(context, user, folder_scope,
        request.query_params.get("directory") or context.workspace_root, list_root=True)
    if resource is None:
        raise HTTPException(status_code=400, detail="Invalid workspace directory")
    if resource.history:
        raise HTTPException(status_code=409, detail="Historical workspace files are read-only")
    relative_path = request.query_params.get("relative_path")
    if relative_path is not None:
        from open_webui.routers.agent_files import _relative_path

        relative_path = _relative_path(relative_path)
        if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in relative_path.split("/")):
            raise HTTPException(status_code=400, detail="Invalid upload path")
        parent = str(PurePosixPath(relative_path).parent)
        if parent != ".":
            # Resolve the selected Files directory before appending new folder
            # names: the native Session cwd may now be a historical directory.
            resource = replace(resource,
                relative=os.path.normpath(os.path.join(resource.relative, parent)),
                view_path=f"{resource.view_path}/{parent}")
    directory = resource.path

    scope = (resource.scope if folder_scope is not None or resource.scope.root != context.workspace_root
        else _dsh_file_scope(user, context))
    uploaded = await upload_to_workspace(
        request,
        user,
        os.path.relpath(directory, scope.root),
        scope,
        session_id=context.harness_session_id,
    )
    absolute_path = scope.terminal_path(uploaded["path"])
    uploaded["path"] = (f"{resource.view_path}/{os.path.basename(absolute_path)}" if folder_scope is not None
                        else os.path.relpath(absolute_path, resource.scope.root))
    if folder_scope is not None or resource.scope.root != context.workspace_root:
        uploaded["absolute_path"] = absolute_path
    _invalidate_workspace_listing(user, context)
    return uploaded


class DshFileCompareForm(BaseModel):
    original: str = Field(min_length=1, max_length=4096)
    revised: str = Field(min_length=1, max_length=4096)
    ignore_whitespace: bool = False


@router.post("/chats/{chat_id}/_wangh/workspace/compare")
async def compare_dsh_workspace_files(
    request: Request,
    chat_id: str,
    form: DshFileCompareForm,
    user=Depends(get_verified_user),
) -> Response:
    """Compare only files inside the caller's currently authorized chat workspace."""
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    scope = await _current_folder_file_scope(user, context)
    original_resource = await _resolved_folder_resource_path(request, context, user, scope, form.original)
    revised_resource = await _resolved_folder_resource_path(request, context, user, scope, form.revised)
    if original_resource is None or revised_resource is None:
        raise HTTPException(status_code=400, detail="Invalid workspace file path")
    original, revised = original_resource.path, revised_resource.path
    root = os.path.commonpath((original_resource.scope.root, revised_resource.scope.root))
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
    terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
    comparison = asyncio.create_task(_terminal_http(
        target, "POST", "files/compare", terminal_id,
        payload={"original": original, "revised": revised, "root": root,
                 "ignore_whitespace": form.ignore_whitespace},
        timeout_seconds=65,
        max_response_bytes=16 * 1024 * 1024,
    ))

    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        done, _ = await asyncio.wait({comparison, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            raise HTTPException(status_code=499, detail="File comparison cancelled")
        code, body = await comparison
    finally:
        comparison.cancel()
        disconnected.cancel()
        await asyncio.gather(comparison, disconnected, return_exceptions=True)
    if code >= 400:
        raise HTTPException(status_code=code if 400 <= code < 500 else 502,
                            detail=_terminal_failure(body, "File comparison failed"))
    return Response(body, media_type="application/json")


@router.post("/chats/{chat_id}/_wangh/workspace/write")
async def write_dsh_chat_workspace_file(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict[str, object]:
    """Write one UTF-8 file through the chat's existing Terminal executor."""

    context = await _resolve_scoped_surface_context(request, user, chat_id)
    try:
        body = await request.json()
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="Workspace file content is required"
        )
    if not isinstance(body, dict) or not isinstance(body.get("content"), str):
        raise HTTPException(
            status_code=400, detail="Workspace file content is required"
        )
    folder_scope = await _current_folder_file_scope(user, context)
    resource = await _resolved_folder_resource_path(request, context, user, folder_scope, body.get("path"))
    if resource is None or resource.relative == ".":
        raise HTTPException(status_code=400, detail="Invalid workspace file path")
    if resource.history:
        raise HTTPException(status_code=409, detail="Historical workspace files are read-only")
    if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in resource.relative.split("/")):
        raise HTTPException(status_code=404, detail="Private workspace files are unavailable")
    path = resource.path

    target = await _resolve_terminal_target(
        request, user, context_id=context.terminal_context_id
    )
    terminal_id = _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root
    )
    content = body["content"]
    from open_webui.routers.agent_files import _validate_workspace_text, _workspace_text_bytes

    encoded = _workspace_text_bytes(content)
    if len(encoded) > _WORKSPACE_FILE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Workspace file is too large to edit")

    # The scoped download rejects links escaping the root and refuses missing
    # or non-regular files before the executor's create-capable write API.
    check_status, original = await _terminal_http(
        target, "GET", "files/download", terminal_id,
        query={"path": path, "root": resource.scope.root, "max_bytes": str(_WORKSPACE_FILE_MAX_BYTES)},
        max_response_bytes=_WORKSPACE_FILE_MAX_BYTES,
    )
    if check_status != 200:
        raise HTTPException(status_code=check_status if 400 <= check_status < 500 else 502,
                            detail=_terminal_failure(original, "Workspace file could not be opened for saving"))
    _validate_workspace_text(original)
    status_code, response_body = await _terminal_http(
        target,
        "POST",
        "files/write",
        terminal_id,
        payload={"path": path, "content": content},
    )
    if status_code >= 400:
        raise HTTPException(
            status_code=status_code if 400 <= status_code < 500 else 502,
            detail=_terminal_failure(
                response_body, "Workspace file could not be saved"
            ),
        )
    size = len(encoded)
    project_id = resource.scope.project_id
    if project_id is not None:
        StorageLedger.observe_file(
            user_id=str(user.id),
            workspace_id=f"{workspace_key(str(user.id))}:project:{int(project_id)}",
            path=os.path.relpath(path, project_workspace_path(int(project_id))),
            size_bytes=size,
            content_type=_workspace_media_type(path),
            session_id=context.harness_session_id,
            metadata={"source": "dsh.workspace.write"},
        )
    _invalidate_workspace_listing(user, context)
    return {"path": path, "size": size}


class _WorkspaceDownloadResponse(StreamingResponse):
    def __init__(self, upstream: aiohttp.ClientResponse, filename: str, *, inline_pdf: bool = False):
        self.upstream = upstream
        headers = {
            key.lower(): value for key, value in upstream.headers.items()
            if key.lower() in {
                "content-type", "content-length", "content-range",
                "accept-ranges", "etag", "last-modified",
            }
        }
        if inline_pdf and not headers.get("content-type", "").startswith("multipart/byteranges"):
            headers["content-type"] = "application/pdf"
        super().__init__(
            upstream.content.iter_chunked(64 * 1024),
            status_code=upstream.status,
            media_type="application/octet-stream",
            headers={
                **headers,
                "Content-Disposition": f"{'inline' if inline_pdf else 'attachment'}; filename*=UTF-8''{quote(filename, safe='')}",
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.upstream.release()


@router.api_route("/chats/{chat_id}/_wangh/workspace/download", methods=["GET", "HEAD"])
async def download_dsh_chat_workspace_file(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> Response:
    """Download original bytes from the owned conversation's executor."""
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    raw_path = request.query_params.get("path")
    if not raw_path or "\x00" in raw_path:
        raise HTTPException(status_code=400, detail="Invalid workspace file path")
    folder_scope = await _current_folder_file_scope(user, context)
    resource = await _resolved_folder_resource_path(request, context, user, folder_scope, raw_path)
    if resource is None:
        raise HTTPException(status_code=400, detail="Invalid workspace file path")
    root, path = resource.scope.root, resource.path
    preview = request.query_params.get("preview")
    office = preview == "office"
    inline_pdf = preview in {"pdf", "office"}
    if preview == "pdf" and os.path.splitext(path)[1].lower() != ".pdf":
        raise HTTPException(status_code=415, detail="Only PDF files support inline preview")
    if office and os.path.splitext(path)[1].lower() not in {".doc", ".docx", ".ppt", ".pptx"}:
        raise HTTPException(status_code=415, detail="Unsupported Office document")
    upstream = await _open_scoped_workspace_download(
        request, user, context, path, method=request.method, workspace_root=root,
        byte_range=request.headers.get("range"), if_range=request.headers.get("if-range"),
        max_bytes=_WORKSPACE_FILE_MAX_BYTES if preview else None, preview=office,
    )
    if upstream.status not in {200, 206, 400, 416}:
        upstream.release()
        raise HTTPException(
            status_code=upstream.status if upstream.status in {403, 404, 413, 422, 429, 503, 504} else 502,
            detail="File is too large to preview" if upstream.status == 413 else "Workspace file could not be downloaded",
        )
    return _WorkspaceDownloadResponse(upstream, os.path.basename(path), inline_pdf=inline_pdf)


class DshWorkspaceArchiveEntry(BaseModel):
    path: str = Field(min_length=1, max_length=8192)
    name: str = Field(min_length=1, max_length=512)


class DshWorkspaceArchiveForm(BaseModel):
    entries: list[DshWorkspaceArchiveEntry] = Field(min_length=1, max_length=500)


@router.post("/chats/{chat_id}/_wangh/workspace/archive")
async def archive_dsh_workspace_files(
    request: Request, chat_id: str, form: DshWorkspaceArchiveForm,
    user=Depends(get_verified_user),
) -> Response:
    """Stream one ZIP after authorizing every selection in the current Files view."""
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    folder_scope = await _current_folder_file_scope(user, context)
    resources = []
    for entry in form.entries:
        if not _workspace_name_is_safe(entry.name) or entry.name in PRIVATE_WORKSPACE_DIRECTORIES:
            raise HTTPException(400, "Invalid archive entry name")
        resource = await _resolved_folder_resource_path(request, context, user, folder_scope, entry.path)
        if (resource is None or resource.relative == "." or resource.history
                or any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in resource.relative.split("/"))):
            raise HTTPException(400, "Invalid workspace archive path")
        resources.append((resource, entry.name))
    # A selected parent already contains its descendants. Repeat the client
    # reduction after resolving virtual aliases to the executor's real paths.
    selected = []
    for resource, name in resources:
        if any(resource.path.startswith(f"{parent.path}/") for parent, _ in resources):
            continue
        if not any(resource.path == previous.path for previous, _ in selected):
            selected.append((resource, name))
    target = _terminal_target(await _resolve_terminal_target(request, user, context_id=context.terminal_context_id))
    terminal_id = _terminal_session_id(str(user.id), context.chat_id, context.workspace_root)
    session = await _get_proxy_session()
    upstream = await session.request("POST", _upstream_url(target, "files/workspace/archive", ""),
        json={"paths": [resource.path for resource, _ in selected],
              "roots": [resource.scope.root for resource, _ in selected],
              "names": [name for _, name in selected],
              "exclude": sorted(PRIVATE_WORKSPACE_DIRECTORIES)},
        headers={**target.headers, "X-Session-Id": terminal_id},
        timeout=aiohttp.ClientTimeout(total=None, connect=15, sock_read=600))
    if upstream.status != 200:
        upstream.release()
        if upstream.status == 404:
            raise HTTPException(503, {"code": "workspace-updating"})
        raise HTTPException(upstream.status if upstream.status in {400, 403, 413, 422, 429, 503, 504} else 502,
                            "Workspace files could not be downloaded")
    return _WorkspaceDownloadResponse(upstream, "download.zip")


@router.post("/chats/{chat_id}/_wangh/workspace/entry")
async def change_dsh_chat_workspace_entry(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict[str, object]:
    """Rename, recycle, or undo recycling one entry in the current conversation directory."""

    context = await _resolve_scoped_surface_context(request, user, chat_id)
    try:
        body = await request.json()
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Workspace entry is required")
    if not isinstance(body, dict) or body.get("action") not in ("rename", "move", "trash", "restore"):
        raise HTTPException(status_code=400, detail="Invalid workspace entry action")
    folder_scope = await _current_folder_file_scope(user, context)
    resource = _folder_resource_path(context, user, folder_scope, body.get("path"))
    if resource is None or resource.relative == ".":
        raise HTTPException(status_code=400, detail="Invalid workspace entry path")
    if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in resource.relative.split("/")):
        raise HTTPException(status_code=409, detail="Private workspace directories cannot be changed")
    resource = await _resolved_folder_resource_path(request, context, user, folder_scope, body.get("path"))
    if resource is None:
        raise HTTPException(status_code=400, detail="Invalid workspace entry path")
    if resource.relative == "." or any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in resource.relative.split("/")):
        raise HTTPException(status_code=409, detail="Private workspace directories cannot be changed")
    if resource.history:
        # Earlier roots stay readable for old links; the current folder or
        # chat directory is the only place files are changed.
        raise HTTPException(status_code=409, detail="Historical workspace files are read-only")
    path = resource.path
    action = body["action"]
    if action == "restore":
        return await _restore_dsh_chat_workspace_entry(request, user, context, resource.scope, body.get("trash_id"))
    destination = None
    if action == "rename":
        name = body.get("name")
        if not _workspace_name_is_safe(name) or name in PRIVATE_WORKSPACE_DIRECTORIES:
            raise HTTPException(status_code=400, detail="Invalid workspace entry name")
        destination = os.path.join(os.path.dirname(path), name)
    elif action == "move":
        parent = await _resolved_folder_resource_path(
            request, context, user, folder_scope, body.get("destination"), list_root=True)
        if parent is None or parent.history or parent.scope.root != resource.scope.root:
            raise HTTPException(status_code=400, detail="Invalid destination directory")
        if any(part in PRIVATE_WORKSPACE_DIRECTORIES for part in parent.relative.split("/")):
            raise HTTPException(status_code=400, detail="Invalid destination directory")
        destination = os.path.join(parent.path, os.path.basename(path))
        if destination == path:
            return {"path": path, "action": action}
        if parent.path == path or parent.path.startswith(f"{path}/"):
            raise HTTPException(status_code=400, detail="A folder cannot be moved into itself")

    target = await _resolve_terminal_target(
        request, user, context_id=context.terminal_context_id
    )
    terminal_id = _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root
    )
    trash_id = uuid.uuid4().hex if action == "trash" else None
    payload = (
        {"path": path, "trash_id": trash_id}
        if action == "trash"
        else {"source": path, "destination": destination}
    )
    payload["workspace_root"] = resource.scope.root
    status_code, response_body = await _terminal_http(
        target,
        "POST",
        "files/trash" if action == "trash" else "files/move",
        terminal_id,
        payload=payload,
    )
    if status_code >= 400:
        raise HTTPException(
            status_code=status_code,
            detail=_terminal_failure(
                response_body, "Workspace entry could not be changed"
            ),
        )
    result = _terminal_json_object(response_body)
    if result is None:
        raise HTTPException(status_code=502, detail="Invalid workspace entry response")
    project_id = resource.scope.project_id
    if project_id is not None and PurePosixPath(path).is_relative_to(project_workspace_path(int(project_id))):
        workspace_id = f"{workspace_key(str(user.id))}:project:{int(project_id)}"
        storage_root = project_workspace_path(int(project_id))
        relative = os.path.relpath(path, storage_root)
        try:
            if action in ("rename", "move"):
                StorageLedger.move_prefix(
                    user_id=str(user.id),
                    workspace_id=workspace_id,
                    source=relative,
                    destination=os.path.relpath(destination, storage_root),
                )
            else:
                StorageLedger.mark_deleted_prefix(
                    user_id=str(user.id),
                    workspace_id=workspace_id,
                    path=relative,
                    metadata={"trash_id": trash_id, "trash_root_path": relative},
                )
        except Exception:
            await _terminal_http(
                target,
                "POST",
                "files/trash/restore" if action == "trash" else "files/move",
                terminal_id,
                payload=(
                    {"trash_id": trash_id, "workspace_root": resource.scope.root}
                    if action == "trash"
                    else {
                        "source": destination,
                        "destination": path,
                        "workspace_root": resource.scope.root,
                    }
                ),
            )
            raise
    if action in ("rename", "move"):
        from open_webui.routers.agent_files import move_file_locations

        await asyncio.to_thread(
            move_file_locations,
            str(user.id),
            resource.scope.root,
            str(PurePosixPath(path).relative_to(resource.scope.root)),
            resource.scope.root,
            str(PurePosixPath(destination).relative_to(resource.scope.root)),
        )
    else:
        await asyncio.to_thread(_workspace_upload_lifecycle, resource.scope, "mark_deleted_prefix",
            path=str(PurePosixPath(path).relative_to(resource.scope.root)),
            metadata={"trash_id": trash_id, "trash_root_path": resource.relative})
    _invalidate_workspace_listing(user, context)
    return {"path": destination or path, "action": action, **({"trash_id": trash_id} if trash_id else {})}


async def _restore_dsh_chat_workspace_entry(request, user, context, scope, trash_id) -> dict[str, object]:
    """Undo a recent move to trash; the caller resolved the entry's original path."""
    if not isinstance(trash_id, str) or not re.fullmatch(r"[0-9a-f]{32}", trash_id):
        raise HTTPException(status_code=400, detail="Trash entry is required")
    target = await _resolve_terminal_target(request, user, context_id=context.terminal_context_id)
    status_code, response_body = await _terminal_http(
        target, "POST", "files/trash/restore",
        _terminal_session_id(str(user.id), context.chat_id, context.workspace_root),
        payload={"trash_id": trash_id, "workspace_root": scope.root},
    )
    if status_code >= 400:
        raise HTTPException(status_code=status_code,
            detail=_terminal_failure(response_body, "Workspace entry could not be restored"))
    result = _terminal_json_object(response_body)
    if result is None:
        raise HTTPException(status_code=502, detail="Invalid workspace entry response")
    if scope.project_id is not None:
        StorageLedger.restore_trash(user_id=str(user.id),
            workspace_id=f"{workspace_key(str(user.id))}:project:{int(scope.project_id)}", trash_id=trash_id)
    await asyncio.to_thread(_workspace_upload_lifecycle, scope, "restore_trash", trash_id=trash_id)
    _invalidate_workspace_listing(user, context)
    return {"action": "restore"}


async def _resolve_workspace_directory(
    request: Request, user, context: DshChatContext, path: str
) -> str:
    """Resolve and inspect a selected directory inside the user's executor."""
    target = await _resolve_terminal_target(
        request, user, context_id=context.terminal_context_id
    )
    if not target.direct:
        raise HTTPException(
            status_code=503, detail="A direct workspace route is required"
        )
    capability = mint_executor_route_token(
        _terminal_auth_token(target),
        run_id=f"workspace:{context.chat_id}",
        session_id=context.harness_session_id,
        cwd=context.workspace_root,
        expires_at=int(time.time()) + 60,
    )
    scoped_target = replace(target, headers={"Authorization": f"Bearer {capability}"})
    terminal_id = _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root
    )
    code, body = await _terminal_http(
        scoped_target,
        "POST",
        "executor/v1/fs",
        terminal_id,
        payload={"action": "resolve", "path": path},
    )
    if code >= 400:
        raise HTTPException(
            status_code=code, detail=_terminal_failure(body, "Directory is unavailable")
        )
    resolved = _terminal_json_object(body)
    root = _workspace_rpc_path(context, resolved.get("targetKey") if resolved else None)
    if root is None:
        raise HTTPException(
            status_code=502, detail="Invalid workspace directory response"
        )
    code, body = await _terminal_http(
        scoped_target,
        "POST",
        "executor/v1/fs",
        terminal_id,
        payload={"action": "stat", "target": root},
    )
    if code >= 400:
        raise HTTPException(
            status_code=code, detail=_terminal_failure(body, "Directory is unavailable")
        )
    result = _terminal_json_object(body)
    if (
        not result
        or not isinstance(result.get("info"), dict)
        or result["info"].get("type") != "directory"
    ):
        raise HTTPException(status_code=404, detail="Directory not found")
    return root


@router.put("/chats/{chat_id}/_wangh/workspace")
async def bind_dsh_chat_workspace(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict[str, object]:
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    try:
        body = await request.json()
    except (TypeError, ValueError):
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="workspace selection is required")

    create_form: ProjectForm | None = None
    create_folder_name: str | None = None
    create_folder_parent_id: str | None = None
    requested_folder_id: str | None = None
    requested_directory: str | None = None
    if "directory" in body:
        if not isinstance(body["directory"], str):
            raise HTTPException(status_code=400, detail="Directory is invalid")
        requested_directory = _workspace_rpc_path(context, body["directory"])
        if requested_directory is None:
            raise HTTPException(
                status_code=400, detail="Directory is outside this workspace"
            )
        raw_project_id = _session_value(context.session, "project_id")
    elif "createFolder" in body:
        raw_create_folder = body.get("createFolder")
        if not isinstance(raw_create_folder, dict):
            raise HTTPException(status_code=400, detail="createFolder is invalid")
        create_folder_name = str(raw_create_folder.get("name") or "").strip()
        if (
            not create_folder_name
            or "/" in create_folder_name
            or "\\" in create_folder_name
        ):
            raise HTTPException(status_code=400, detail="Folder name is invalid")
        raw_parent_id = raw_create_folder.get("parentId")
        create_folder_parent_id = (
            str(raw_parent_id).strip() if raw_parent_id not in (None, "") else None
        )
        raw_project_id = None
    elif "create" in body:
        raw_create = body.get("create")
        if not isinstance(raw_create, dict):
            raise HTTPException(status_code=400, detail="create is invalid")
        try:
            create_form = ProjectForm.model_validate(raw_create)
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        raw_project_id = None
    elif "projectId" in body or "folderId" in body:
        raw_project_id = body.get("projectId")
        raw_folder_id = body.get("folderId")
        if raw_folder_id is not None:
            requested_folder_id = str(raw_folder_id).strip()
            if not requested_folder_id:
                raise HTTPException(status_code=400, detail="folderId is invalid")
    else:
        raise HTTPException(
            status_code=400, detail="folderId, createFolder, or projectId is required"
        )
    folder_selection = requested_directory is None and create_form is None and (
        "folderId" in body or "createFolder" in body
    )
    if raw_project_id is None:
        project_id = None
    elif isinstance(raw_project_id, bool):
        raise HTTPException(status_code=400, detail="projectId is invalid")
    else:
        try:
            project_id = int(raw_project_id)
        except (TypeError, ValueError) as error:
            raise HTTPException(
                status_code=400, detail="projectId is invalid"
            ) from error
        if project_id <= 0:
            raise HTTPException(status_code=400, detail="projectId is invalid")

    lock_key = (id(asyncio.get_running_loop()), str(user.id), str(chat_id))
    lock = _workspace_rebind_locks.setdefault(lock_key, asyncio.Lock())
    initialization_lock = _draft_materialization_locks.setdefault((str(user.id), chat_id), asyncio.Lock())
    async with lock, initialization_lock:
        # A second tab may have completed the same request while this one was
        # waiting. Re-resolve under the lock before allocating another session.
        context = _resolve_chat_context(user, chat_id)
        ephemeral = not _session_value(context.session, "id")
        # A nullable-chat native session is still a browser draft until the
        # first prompt is admitted, even if DSH already created its header.
        browser_draft = (
            _is_dsh_draft_id(context.chat_id)
            and _session_value(context.session, "chat_id") in (None, "")
            and Chats.get_chat_by_id(context.chat_id) is None
        )
        if folder_selection and (ephemeral or browser_draft) and Agents.has_run_for_chat(str(user.id), context.chat_id):
            raise HTTPException(status_code=409, detail="Workspace is locked after the first message")
        if requested_directory is not None:
            if Agents.has_run_for_chat(str(user.id), context.chat_id):
                raise HTTPException(
                    status_code=409,
                    detail="Workspace is locked after the first message",
                )
            if _workspace_rpc_path(context, requested_directory) is None:
                raise HTTPException(
                    status_code=409,
                    detail="Workspace changed in another browser session",
                )
            requested_directory = await _resolve_workspace_directory(
                request, user, context, requested_directory
            )
            owned = Folders.get_folders_by_user_id(str(user.id)) or []
            directories = folder_workspace_bindings(owned)
            existing = next(
                (
                    item
                    for item in owned
                    if directories[item.id].root == requested_directory
                ),
                None,
            )
            if existing is None:
                current = next(
                    (
                        item
                        for item in directories.values()
                        if item.root == context.workspace_root
                    ),
                    None,
                )
                relative = os.path.relpath(requested_directory, context.workspace_root)
                label = (
                    current.label
                    if current
                    else os.path.basename(context.workspace_root)
                )
                if relative != ".":
                    label = f"{label}/{relative}"
                directory = FolderWorkspace(
                    root=requested_directory,
                    label=label,
                    project_id=_session_value(context.session, "project_id"),
                )
                existing = Folders.insert_new_folder(
                    str(user.id),
                    FolderForm(
                        name=os.path.basename(requested_directory),
                        meta=directory.metadata(),
                    ),
                )
                if existing is None:
                    raise HTTPException(
                        status_code=409, detail="Directory could not be added"
                    )
            requested_folder_id = existing.id
        project = None
        created_project_id: int | None = None
        if create_form is not None:
            try:
                project = Projects.create_project(str(user.id), create_form)
            except (TypeError, ValueError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
            project_id = project.id
            created_project_id = project.id

        if create_folder_name is not None:
            if (
                create_folder_parent_id is not None
                and Folders.get_folder_by_id_and_user_id(
                    create_folder_parent_id, str(user.id)
                )
                is None
            ):
                raise HTTPException(status_code=404, detail="Parent folder not found")
            created_folder = Folders.insert_new_folder(
                str(user.id),
                FolderForm(name=create_folder_name),
                parent_id=create_folder_parent_id,
            )
            if created_folder is None:
                raise HTTPException(
                    status_code=409, detail="Folder could not be created"
                )
            requested_folder_id = str(created_folder.id)

        def discard_created_project() -> None:
            if created_project_id is None:
                return
            try:
                Projects.delete_project_by_id(created_project_id, str(user.id))
            except Exception:
                log.error(
                    "Could not discard unbound WanglabAI project %s",
                    created_project_id,
                    exc_info=True,
                )

        current_id = _session_value(context.session, "project_id")

        def require_unadmitted_draft() -> None:
            if not (ephemeral or browser_draft):
                return
            current = _resolve_chat_context(user, chat_id)
            if current.harness_session_id != context.harness_session_id:
                discard_created_project()
                raise HTTPException(status_code=409, detail="Workspace changed in another browser session")
            if Agents.has_run_for_chat(str(user.id), context.chat_id):
                discard_created_project()
                raise HTTPException(status_code=409, detail="Workspace is locked after the first message")

        if project is None and project_id is not None:
            project = Projects.get_project_by_id(project_id, str(user.id))
        if project_id is not None and project is None:
            discard_created_project()
            raise HTTPException(status_code=404, detail="WanglabAI project not found")
        try:
            folder_id, folders, inferred_project_id = _select_workspace_folder(
                str(user.id),
                project_id,
                _chat_value(project, "name"),
                requested_folder_id,
            )
        except ValueError as error:
            discard_created_project()
            raise HTTPException(status_code=400, detail=str(error)) from error
        if project_id is None and inferred_project_id is not None:
            project_id = inferred_project_id
            project = Projects.get_project_by_id(project_id, str(user.id))
            if project is None:
                discard_created_project()
                raise HTTPException(
                    status_code=404, detail="WanglabAI project not found"
                )
        current_folder_id = _workspace_folder_id(context, folders)
        directory = folder_workspace_bindings(folders).get(folder_id)
        next_root = (
            directory.root
            if directory
            else conversation_workspace_path(project_id, str(user.id), context.chat_id)
        )

        if folder_selection and (ephemeral or browser_draft):
            # Filing a draft changes its effective executor cwd, not the
            # native header/history cwd. Keeping the same native identity
            # also preserves its model, permissions, plan and tool choices.
            require_unadmitted_draft()
            try:
                if ephemeral:
                    if not _update_ephemeral_draft(
                        str(user.id), context.chat_id, project_id=project_id,
                        workspace_folder_id=folder_id, workspace_folder_selected=True,
                    ):
                        raise ValueError("WanglabAI draft session not found")
                else:
                    rebound_session = Agents.bind_draft_session_to_project(
                        context.harness_session_id, user_id=str(user.id),
                        project_id=project_id, folder_id=folder_id,
                        draft_route_id=context.chat_id,
                        next_harness_session_id=context.harness_session_id,
                        workspace_root=context.workspace_root,
                        workspace_folder_selected=True,
                        expected_context_version=_session_value(context.session, "context_version"),
                    )
                    if rebound_session is None:
                        raise ValueError("WanglabAI draft session not found")
            except AgentRunConflict as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            except ValueError as error:
                raise HTTPException(status_code=404, detail=str(error)) from error
            rebound = _resolve_chat_context(user, chat_id, request)
            return {**(await _embedded_workspace_binding(request, user, rebound)), "reload": False}

        if current_id == project_id and context.workspace_root == next_root:
            if current_folder_id == folder_id:
                rebound = _resolve_chat_context(user, chat_id, request)
                return {**(await _embedded_workspace_binding(request, user, rebound)), "reload": False}
            require_unadmitted_draft()
            try:
                if ephemeral:
                    if not _update_ephemeral_draft(
                        str(user.id),
                        context.chat_id,
                        project_id=project_id,
                        workspace_folder_id=folder_id,
                        workspace_root=next_root,
                    ):
                        raise ValueError("WanglabAI draft session not found")
                elif browser_draft:
                    rebound_session = Agents.bind_draft_session_to_project(
                        context.harness_session_id,
                        user_id=str(user.id),
                        project_id=project_id,
                        folder_id=folder_id,
                        draft_route_id=context.chat_id,
                        next_harness_session_id=context.harness_session_id,
                        workspace_root=next_root,
                    )
                    if rebound_session is None:
                        raise ValueError("WanglabAI draft session not found")
                else:
                    Agents.bind_empty_chat_workspace(
                        context.chat_id,
                        user_id=str(user.id),
                        project_id=project_id,
                        folder_id=folder_id,
                        harness_session_id=context.harness_session_id,
                        expected_harness_session_id=context.harness_session_id,
                        workspace_root=next_root,
                    )
            except AgentRunConflict as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            except ValueError as error:
                raise HTTPException(status_code=404, detail=str(error)) from error
            rebound = _resolve_chat_context(user, chat_id, request)
            return {**(await _embedded_workspace_binding(request, user, rebound)), "reload": False}

        previous_session_id = context.harness_session_id
        previous_native_created = (
            not ephemeral
            or _draft_contexts.get((str(user.id), context.chat_id), {}).get(
                "native_harness_session_id"
            )
            == previous_session_id
        )
        next_session_id = _workspace_harness_session_id(
            str(user.id),
            context.chat_id,
            project_id,
            previous_session_id,
            next_root,
        )
        defer_native_create = ephemeral or browser_draft
        pending_initialization = _workspace_initialization(user, context)
        if defer_native_create and previous_native_created and pending_initialization is None:
            source_target = await _resolve_target(
                request, user, context_id=context.terminal_context_id,
                affinity_key=previous_session_id, agent_session=context.session,
            )
            # ``session.history`` is a message read and deliberately omits
            # projections.  Use the dedicated cold-safe projection RPC so
            # permission/plan/capability state is actually captured.
            projections = await _target_rpc(source_target, "session.projections",
                {"sessionId": previous_session_id},
                rpc_id=f"workspace-settings:{uuid.uuid4().hex}")
            values = projections.get("values") if isinstance(projections, dict) else None
            if not isinstance(values, dict):
                raise HTTPException(status_code=503, detail="Conversation settings are unavailable")
            pending_initialization = {"values": {key: values[key] for key in (
                "permissions", "plan", "enabledTools", "enabledSkills", "modelSelection",
            ) if key in values}}
        if pending_initialization is not None:
            pending_initialization = {**pending_initialization, "session_id": next_session_id}
        target: DshProxyTarget | None = None
        archive = None
        if not defer_native_create:
            try:
                target = await _resolve_target(
                    request,
                    user,
                    context_id=context.terminal_context_id,
                    affinity_key=previous_session_id,
                    agent_session=context.session,
                )
            except Exception:
                discard_created_project()
                raise

            async def archive(session_id: str) -> None:
                try:
                    await _target_rpc(
                        target,
                        "workspace.archiveSession",
                        {"sessionId": session_id},
                        rpc_id=f"wangh-workspace-archive:{chat_id}:{uuid.uuid4().hex}",
                    )
                except RuntimeError as error:
                    # An absent old session is already released from DSH's live
                    # registry and therefore satisfies the cleanup invariant.
                    if "session-not-found" not in str(error):
                        raise

            mode_id = _session_agent_mode(context)
            if not mode_id:
                mode_id, _ = _default_agent_mode(user)
            created = None
            try:
                created = await _target_rpc(
                    target,
                    "session.create",
                    {
                        "sessionId": next_session_id,
                        "cwd": next_root,
                        "agentPreset": _wire_dsh_agent_preset(mode_id, user),
                        "permissionPreset": _default_terminal_permission(user),
                        "webToolDefaults": session_web_tool_defaults(),
                    },
                    rpc_id=f"wangh-workspace-create:{chat_id}:{uuid.uuid4().hex}",
                )
                if str(created.get("sessionId") or "") != next_session_id:
                    raise RuntimeError(
                        "DSH session.create returned a different session id"
                    )
                # ``session.create`` returns only its identity on current DSH
                # hosts.  This request selected a new deterministic identity
                # from the previous binding, so a successful response is the
                # creation fact used to apply the saved mode capabilities.
                await _apply_agent_mode_capabilities(target, user, next_session_id, mode_id)
            except Exception as error:
                if isinstance(created, dict) and created.get("sessionId") == next_session_id:
                    try:
                        await archive(next_session_id)
                    except Exception:
                        log.warning("Could not archive uninitialized DSH workspace session %s", next_session_id, exc_info=True)
                discard_created_project()
                raise HTTPException(
                    status_code=503,
                    detail="WanglabAI could not prepare the selected workspace",
                ) from error
        # Reading the source projections can yield to first-prompt admission.
        # Reject its durable Run before changing the binding; that prompt may
        # already be waiting for our initialization lock to materialize.
        require_unadmitted_draft()
        try:
            if ephemeral:
                rebound_session = _update_ephemeral_draft(
                    str(user.id),
                    context.chat_id,
                    project_id=project_id,
                    workspace_folder_id=folder_id,
                    workspace_root=next_root,
                    harness_session_id=next_session_id,
                )
                if not rebound_session:
                    raise ValueError("WanglabAI draft session not found")
            elif browser_draft:
                rebound_session = Agents.bind_draft_session_to_project(
                    previous_session_id,
                    user_id=str(user.id),
                    project_id=project_id,
                    folder_id=folder_id,
                    draft_route_id=context.chat_id,
                    next_harness_session_id=next_session_id,
                    workspace_root=next_root,
                )
                if rebound_session is None:
                    raise ValueError("WanglabAI draft session not found")
            else:
                Agents.bind_empty_chat_workspace(
                    context.chat_id,
                    user_id=str(user.id),
                    project_id=project_id,
                    folder_id=folder_id,
                    harness_session_id=next_session_id,
                    expected_harness_session_id=previous_session_id,
                    workspace_root=next_root,
                )
        except Exception as error:
            if archive is not None:
                try:
                    await archive(next_session_id)
                except Exception:
                    log.warning(
                        "Could not archive unused DSH workspace session %s",
                        next_session_id,
                        exc_info=True,
                    )
            if isinstance(error, AgentRunConflict):
                discard_created_project()
                raise HTTPException(status_code=409, detail=str(error)) from error
            if isinstance(error, ValueError):
                discard_created_project()
                raise HTTPException(status_code=404, detail=str(error)) from error
            discard_created_project()
            log.error(
                "Could not persist DSH workspace binding for chat %s",
                chat_id,
                exc_info=True,
            )
            raise HTTPException(
                status_code=503,
                detail="WanglabAI could not save the selected workspace",
            ) from error

        if pending_initialization is not None:
            rebound = _resolve_chat_context(user, chat_id, request)
            _save_workspace_initialization(user, rebound, pending_initialization)
        if not previous_native_created:
            rebound = _resolve_chat_context(user, chat_id, request)
            return {**(await _embedded_workspace_binding(request, user, rebound)), "reload": False}
        if defer_native_create:
            # The resident embedded runtime creates the new native session
            # after it receives this committed binding. Keep old-session
            # cleanup off the request path so selecting a Workspace does not
            # block the Hero.
            archive_task = asyncio.create_task(
                _archive_replaced_workspace_session(
                    request,
                    user,
                    chat_id=chat_id,
                    previous_session_id=previous_session_id,
                    context_id=context.terminal_context_id,
                    affinity_key=previous_session_id,
                    agent_session=context.session,
                )
            )
        else:

            async def archive_previous() -> None:
                try:
                    await archive(previous_session_id)
                except Exception:
                    log.warning(
                        "Could not archive replaced DSH workspace session %s",
                        previous_session_id,
                        exc_info=True,
                    )

            archive_task = asyncio.create_task(archive_previous())
        _workspace_archive_tasks.add(archive_task)
        archive_task.add_done_callback(_workspace_archive_tasks.discard)

        rebound = _resolve_chat_context(user, chat_id, request)
        return {**(await _embedded_workspace_binding(request, user, rebound)), "reload": False}


@router.get("/chats/{chat_id}/_wangh/billing")
async def dsh_chat_billing(
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict[str, object]:
    """Project authoritative WangH settlement into the embedded conversation."""

    context = _resolve_chat_context(user, chat_id)
    session_id = str(_session_value(context.session, "id") or "")
    if not session_id:
        return {"state": "empty"}
    return await asyncio.to_thread(
        Agents.billing_summary,
        session_id,
        str(user.id),
    )


@router.post("/chats/{chat_id}/_wangh/terminal")
async def create_dsh_chat_terminal(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> dict[str, str]:
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    slot, gpu = await _terminal_options(request)
    execution_root = await _prepare_execution_workspace(request, user, context)
    context = replace(context, executor_root=execution_root)
    target = await _resolve_terminal_target(
        request, user, context_id=context.terminal_context_id,
        **({"gpu": True} if gpu else {}),
    )
    key = _terminal_key(str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu)
    terminal_id = _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu
    )
    redis = _terminal_coordination_redis(request)
    lock = _terminal_locks.setdefault(key, asyncio.Lock())
    async with _terminal_permission_lock(request, user, context), lock:
        sandbox_mode = await _terminal_sandbox_mode(request, user, context)
        async with _terminal_distributed_lock(redis, terminal_id):
            _cancel_terminal_expiry(key)
            # Opening the same conversation tab again reconnects its shell.
            # Recreating an already-live PTY loses scrollback and leaks the old
            # process when the deterministic X-Session-Id is reused.
            reusable = await _terminal_is_reusable(
                target, terminal_id, context.workspace_root, sandbox_mode
            )
            if not reusable:
                # The id is deterministic, so a dead/stale session cannot leave
                # an unbounded family of shells in the shared Terminal service.
                await _delete_terminal(target, terminal_id)
                mkdir_status, mkdir_body = await _terminal_http(
                    target,
                    "POST",
                    "files/mkdir",
                    terminal_id,
                    payload={"path": context.workspace_root},
                )
                if mkdir_status >= 400:
                    raise HTTPException(
                        status_code=502,
                        detail=_terminal_failure(
                            mkdir_body, "Could not create workspace directory"
                        ),
                    )
                cwd_status, cwd_body = await _terminal_http(
                    target,
                    "POST",
                    "files/cwd",
                    terminal_id,
                    payload={"path": context.workspace_root},
                )
                if cwd_status >= 400:
                    raise HTTPException(
                        status_code=502,
                        detail=_terminal_failure(
                            cwd_body, "Could not open workspace directory"
                        ),
                    )
                create_status, create_body = await _terminal_http(
                    target, "POST", "api/terminals", terminal_id,
                    sandbox_mode=sandbox_mode,
                )
                if create_status >= 400:
                    raise HTTPException(
                        status_code=502,
                        detail=_terminal_failure(
                            create_body, "Could not create terminal"
                        ),
                    )
                try:
                    created = json.loads(create_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    await _delete_terminal(target, terminal_id)
                    raise HTTPException(
                        status_code=502, detail="Invalid terminal response"
                    ) from error
                if (
                    not isinstance(created, dict)
                    or str(created.get("id") or "") != terminal_id
                ):
                    await _delete_terminal(target, terminal_id)
                    raise HTTPException(
                        status_code=502, detail="Terminal identity mismatch"
                    )

            lease = uuid.uuid4().hex
            await _issue_terminal_lease(redis, key, terminal_id, lease)
        _terminal_expiry_tasks[key] = asyncio.create_task(
            _expire_unattached_terminal(key, lease, redis, target, terminal_id)
        )
        query = f"?slot={slot}&lease={quote(lease, safe='')}"
        if gpu:
            query += "&gpu=true"
        return {
            "lease": lease,
            "wsPath": (
                f"{_scoped_base_path(context.chat_id)}/_wangh/terminal/ws"
                f"{query}"
            ),
            "closePath": (
                f"{_scoped_base_path(context.chat_id)}/_wangh/terminal"
                f"{query}"
            ),
        }


@router.delete("/chats/{chat_id}/_wangh/terminal", status_code=204)
async def close_dsh_chat_terminal(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> Response:
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    context = await _terminal_execution_context(user, context)
    slot = _terminal_slot(request.query_params.get("slot"))
    gpu = _terminal_gpu(request.query_params.get("gpu"))
    key = _terminal_key(str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu)
    terminal_id = _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu
    )
    redis = _terminal_coordination_redis(request)
    lease = str(request.query_params.get("lease") or "")
    if not lease or not await _terminal_lease_matches(
        redis, key, terminal_id, lease, "created", "attached"
    ):
        return Response(status_code=204)
    try:
        target = await _resolve_terminal_target(
            request, user, context_id=context.terminal_context_id,
            **({"gpu": True, "existing_only": True} if gpu else {}),
        )
    except _WorkspaceExecutorIdle:
        target = None
    lock = _terminal_locks.setdefault(key, asyncio.Lock())
    async with _terminal_permission_lock(request, user, context), lock:
        async with _terminal_distributed_lock(redis, terminal_id):
            if await _terminal_lease_matches(
                redis, key, terminal_id, lease, "created", "attached"
            ):
                _cancel_terminal_expiry(key)
                if target is not None:
                    await _delete_terminal(target, terminal_id)
                await _release_terminal_lease(
                    redis, key, terminal_id, lease, "created", "attached"
                )
    return Response(status_code=204)


@router.api_route(
    "/chats/{chat_id}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
@router.api_route(
    "/chats/{chat_id}/",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def dsh_web_chat_root(
    request: Request,
    chat_id: str,
    user=Depends(get_verified_user),
) -> Response:
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    return await _proxy_http(request, "", user, context=context)


@router.api_route(
    "/chats/{chat_id}/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def dsh_web_chat_proxy(
    request: Request,
    chat_id: str,
    path: str,
    user=Depends(get_verified_user),
) -> Response:
    draft = _draft_contexts.get((str(user.id), chat_id))
    if (
        _is_dsh_draft_id(chat_id)
        and path.strip("/") in {"api/session/create", "api/session.create"}
        and (
            draft is None
            or not draft.get("native_harness_session_id")
            or draft.get("native_harness_session_id") != draft.get("harness_session_id")
        )
    ):
        try:
            # Bound ownership-lock queuing and context discovery as well as RPC work.
            async with asyncio.timeout(_DSH_DRAFT_INITIALIZATION_TIMEOUT_SECONDS):
                return await _dsh_web_chat_proxy_impl(request, chat_id, path, user)
        except asyncio.TimeoutError as error:
            raise HTTPException(status_code=503, detail="WanglabAI conversation initialization timed out") from error
    return await _dsh_web_chat_proxy_impl(request, chat_id, path, user)


async def _dsh_web_chat_proxy_impl(
    request: Request,
    chat_id: str,
    path: str,
    user=Depends(get_verified_user),
) -> Response:
    context = await _resolve_scoped_surface_context(request, user, chat_id)
    if (
        ((str(user.id), chat_id) in _draft_contexts
         or (_is_dsh_draft_id(chat_id) and _session_value(context.session, "chat_id") in (None, "")))
        and path.strip("/") in {
            "api/session/create", "api/session.create", "api/session/modelCatalog", "api/session/selectModel"
        }
    ):
        # Creation publishes the native session before its initial model is selected.
        # Directory reads must wait for that selection to finish.
        lock = _draft_materialization_locks.setdefault(
            (str(user.id), chat_id), asyncio.Lock()
        )
        async with lock:
            context = _ephemeral_draft_context(user, chat_id, None) or _resolve_chat_context(user, chat_id)
            return await _proxy_http(request, path, user, context=context)
    return await _proxy_http(request, path, user, context=context)


async def _websocket_user(websocket: WebSocket):
    token = websocket.cookies.get("token")
    if not token:
        return None
    return await get_verified_user_by_token(token, websocket.app.state.redis)


async def _client_to_upstream(
    websocket: WebSocket,
    upstream: aiohttp.ClientWebSocketResponse,
    *,
    session_id: Optional[str] = None,
    context: Optional[DshChatContext] = None,
    streams: Optional[ScopedStreams] = None,
    workspace_watch=None,
    workspace_path_authorizer=None,
    wire_version: str = DSH_WIRE_VERSION,
    input_activity=None,
) -> None:
    watchers: dict[str, asyncio.Task] = {}

    async def run_workspace_watch(frame, authorize_path):
        stream_id = frame["streamId"]
        task = asyncio.current_task()

        def active():
            return (watchers.get(stream_id) is task and not task.cancelling()
                and streams.streams.get(stream_id) == "workspaceFiles/changes")

        try:
            if authorize_path:
                scoped_frame = await workspace_path_authorizer(frame)
                if not active():
                    return
                # Replace the reservation only after fresh scope discovery. No
                # await separates release/admission, so IDs and limits stay bound.
                streams.close_stream(stream_id)
                try:
                    allowed = (isinstance(scoped_frame, dict)
                        and scoped_frame.get("type") == "open"
                        and scoped_frame.get("streamId") == stream_id
                        and scoped_frame.get("endpoint") == "workspaceFiles/changes"
                        and streams.admit(scoped_frame))
                except (TypeError, ValueError):
                    allowed = False
                if not allowed:
                    await websocket.close(code=1008, reason="session is not bound to this chat")
                    return
                frame = scoped_frame
            if active():
                await workspace_watch(frame)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not active():
                return
            log.info("Workspace resource watch ended: %s", error)
            await websocket.send_json({"type": "error", "streamId": stream_id,
                "error": {"code": "workspace-file/watch-unsupported",
                    "message": "Workspace watch is unavailable",
                    "details": {"path": frame["payload"]["args"]["path"]}}})
            streams.close_stream(stream_id)

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("text") is not None:
                if streams is not None:
                    try:
                        frame = adapt_browser_stream_open(json.loads(message["text"]), wire_version)
                        admission_frame = frame
                        authorize_path = False
                        if (isinstance(frame, dict) and frame.get("type") == "open"
                            and frame.get("endpoint") == "workspaceFiles/changes"
                            and workspace_path_authorizer is not None):
                            payload = frame.get("payload")
                            args = payload.get("args") if isinstance(payload, dict) else None
                            args = args if isinstance(args, dict) else {}
                            path = args.get("path")
                            if (isinstance(path, str) and path and "\x00" not in path and "://" not in path
                                and not workspace_path_allowed(streams.workspace_root, path)):
                                # Reserve through the normal envelope/ownership
                                # validator. This root path is never used for I/O.
                                admission_frame = {**frame, "payload": {**payload,
                                    "args": {**args, "path": streams.workspace_root}}}
                                authorize_path = True
                        allowed = streams.admit(admission_frame)
                    except (TypeError, ValueError):
                        allowed = False
                else:
                    allowed = session_id is None or _scoped_websocket_text_allowed(message["text"], session_id, context=context)
                if not allowed:
                    # A chat-scoped socket must never be usable as a second route
                    # into another DSH session.  Close with a policy error instead
                    # of forwarding the frame and relying on the upstream filter.
                    await websocket.close(
                        code=1008, reason="session is not bound to this chat"
                    )
                    return
                if streams is not None:
                    stream_id = frame["streamId"]
                    if frame["type"] == "cancel":
                        watcher = watchers.pop(stream_id, None)
                        if watcher is not None:
                            watcher.cancel()
                            await asyncio.gather(watcher, return_exceptions=True)
                            continue
                        for key, owner in tuple(_dsh_event_results.items()):
                            if owner is streams and key[3] not in streams.pending:
                                _dsh_event_results.pop(key, None)
                    elif frame["endpoint"] == "workspaceFiles/changes":
                        if workspace_watch is None:
                            await websocket.close(code=1011, reason="Workspace watcher is unavailable")
                            return
                        watcher = asyncio.create_task(run_workspace_watch(frame, authorize_path))
                        watchers[stream_id] = watcher
                        def watcher_done(task, identity=stream_id):
                            if watchers.get(identity) is task:
                                watchers.pop(identity, None)
                            if not task.cancelled():
                                task.exception()
                        watcher.add_done_callback(watcher_done)
                        continue
                await upstream.send_str(json.dumps(frame, ensure_ascii=True, separators=(",", ":"))
                    if streams is not None else message["text"])
            elif message.get("bytes") is not None:
                if streams is not None:
                    await websocket.close(code=1008, reason="DSH Remote requires text frames")
                    return
                await upstream.send_bytes(message["bytes"])
                if message["bytes"] and input_activity is not None:
                    input_activity()
    finally:
        for watcher in watchers.values():
            watcher.cancel()
        await asyncio.gather(*watchers.values(), return_exceptions=True)


async def _watch_executor_workspace(websocket, user, context, streams, frame):
    """Poll retained resources; unchanged files and directories back off from 1.5 to 6 seconds.

    Reuse the successful reader until it fails so files need no repeated list.
    A missing path keeps the stat reader, which reports a directory created
    there as not-regular-file.
    Directory reads retain the shared scoped listing cache and in-flight work;
    scoped mutations wake a backed-off poll immediately.
    """
    stream_id = frame["streamId"]
    args = frame["payload"]["args"]
    path = args["path"]
    previous = None
    ready_sent = False
    preferred_method = "list"
    interval = 1.5
    wakeup = asyncio.Event()
    stop_observing = _workspace_listing_cache.observe(
        _terminal_session_id(str(user.id), context.chat_id, context.workspace_root), wakeup
    )
    try:
        while stream_id in streams.streams:
            invalidated = wakeup.is_set()
            wakeup.clear()
            method = preferred_method
            try:
                response = await _proxy_workspace_resource(websocket, user, context, {
                    "rpcId": stream_id, "method": f"workspaceFiles.{method}",
                    "payload": {"sessionId": args["workspaceFileScopeId"], "path": path}}, polling=True)
                if stream_id not in streams.streams or asyncio.current_task().cancelling():
                    return
                result = json.loads(response.body)["result"]
                stat_result = result if method == "stat" else None
                if not result["ok"] and not (
                    method == "stat" and result["error"]["code"] == "workspace-file/not-found"
                ):
                    method = "stat" if method == "list" else "list"
                    response = await _proxy_workspace_resource(websocket, user, context, {
                        "rpcId": stream_id, "method": f"workspaceFiles.{method}",
                        "payload": {"sessionId": args["workspaceFileScopeId"], "path": path}}, polling=True)
                    result = json.loads(response.body)["result"]
                    if method == "stat":
                        stat_result = result
            except _WorkspaceExecutorIdle:
                # Preserve the current tree while the executor sleeps. An
                # active request will replace the cached route and wake us.
                if stream_id not in streams.streams or asyncio.current_task().cancelling():
                    return
                if not ready_sent:
                    await websocket.send_json({"type": "item", "streamId": stream_id,
                        "value": {"kind": "ready"}})
                    ready_sent = True
                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=6.0)
                except asyncio.TimeoutError:
                    pass
                continue
            if stream_id not in streams.streams or asyncio.current_task().cancelling():
                return
            if result["ok"] or method == "stat":
                preferred_method = method
            if not result["ok"]:
                if stat_result["error"]["code"] not in {
                    "workspace-file/not-found", "workspace-file/not-regular-file"
                }:
                    raise RuntimeError(stat_result["error"]["message"])
                current = {"absolutePath": previous["absolutePath"] if previous else
                    stat_result["error"].get("details", {}).get("path", path), "absent": True}
            elif method == "stat":
                current = {"absolutePath": result["value"].get("absolutePath", path),
                    "version": result["value"]["version"]}
            else:
                current = {"absolutePath": path, "version": hashlib.sha256(
                    json.dumps(result["value"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
            if not ready_sent:
                value = {"kind": "ready"}
                ready_sent = True
            elif current != previous:
                value = {"kind": "change", "change": current}
            else:
                value = None
            interval = min(interval * 2, 6.0) if not invalidated and current == previous else 1.5
            previous = current
            if value is not None:
                await websocket.send_json({"type": "item", "streamId": stream_id, "value": value})
            try:
                await asyncio.wait_for(wakeup.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
    except asyncio.CancelledError:
        raise
    except Exception as error:
        if stream_id not in streams.streams or asyncio.current_task().cancelling():
            return
        log.info("Workspace resource watch ended: %s", error)
        await websocket.send_json({"type": "error", "streamId": stream_id,
            "error": {"code": "workspace-file/watch-unsupported", "message": "Workspace watch is unavailable", "details": {"path": path}}})
        streams.close_stream(stream_id)
    finally:
        stop_observing()


def _scoped_websocket_text_allowed(
    value: object,
    session_id: str,
    *,
    context: Optional[DshChatContext] = None,
) -> bool:
    """Check an inbound JSON frame without changing a legal DSH envelope.

    DSH's browser event sockets are downlinks, but keeping this guard in the
    WangH proxy prevents an older/custom client from using the carrier to
    address a different session. Frames with no explicit session identity are
    left untouched because they are valid for stream-level protocol messages.
    """

    if not isinstance(value, str):
        return False
    try:
        envelope = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return False
    if not isinstance(envelope, dict):
        return False
    if envelope.get("method") in {"session.bindModel", "session.importHistory"}:
        return False
    for key in ("payload", "params"):
        payload = envelope.get(key)
        if not isinstance(payload, dict):
            continue
        frame_session = payload.get("sessionId")
        if frame_session is not None:
            allowed = (
                _scoped_session_allowed(context, frame_session)
                if context is not None
                else str(frame_session) == str(session_id)
            )
            if not allowed:
                return False
    return True


async def _upstream_to_client(
    websocket: WebSocket,
    upstream: aiohttp.ClientWebSocketResponse,
    *,
    session_id: Optional[str] = None,
    context: Optional[DshChatContext] = None,
    streams: Optional[ScopedStreams] = None,
    user_id: Optional[str] = None,
    user=None,
    target: Optional[DshProxyTarget] = None,
    wire_version: str = DSH_WIRE_VERSION,
) -> None:
    async for message in upstream:
        if message.type == aiohttp.WSMsgType.TEXT:
            if streams is not None:
                try:
                    raw_frame = json.loads(message.data)
                    bypass = streams.bypassed_waterfall(raw_frame)
                    if bypass is not None:
                        if target is None:
                            raise ValueError("DSH interaction has no runtime target")
                        await _target_rpc(target, "$events/result", {"args": bypass},
                            rpc_id=f"wangh-waterfall-next:{uuid.uuid4().hex}")
                    frame = streams.filter(raw_frame)
                    for key, owner in tuple(_dsh_event_results.items()):
                        if owner is streams and key[3] not in streams.pending:
                            _dsh_event_results.pop(key, None)
                except (TypeError, ValueError, KeyError):
                    await websocket.close(code=1011, reason="Invalid DSH Remote downlink")
                    return
                if frame is None:
                    continue
                value = frame.get("value", {})
                if value.get("type") == "waterfall" and context is not None:
                    client_id = streams.event_streams[frame["streamId"]]
                    _dsh_event_results[(str(user_id), context.chat_id, client_id, value["eventId"])] = streams
                if user is not None and context is not None and (
                    value.get("type") in {"snapshot", "baseline", "projection", "event"}
                    or (value.get("type") == "emit" and value.get("event") == "api-session/added")
                ):
                    # Only model selections are rewritten. Most stream frames
                    # (text deltas, tool output) carry none; skip the thread hop
                    # and the recursive walk for them.
                    if _may_carry_model_selection(message.data):
                        await asyncio.to_thread(_project_native_model_wire, frame, websocket, user, context)
                    event = value.get("event")
                    if value.get("type") == "event" and isinstance(event, dict) and event.get("type") in {
                        "step/end", "turn/end", "workspace/changes"
                    }:
                        _invalidate_workspace_listing(user, context)
                # Old UTF-16 previews may end in a lone surrogate. Escape only
                # invalid UTF-8; keep normal Chinese and emoji frames compact.
                for outgoing in adapt_browser_stream_item(frame, wire_version):
                    text = json.dumps(outgoing, ensure_ascii=False, separators=(",", ":"))
                    await websocket.send_text(text.encode("utf-8", "backslashreplace").decode("utf-8"))
            else:
                await websocket.send_text(message.data)
        elif message.type == aiohttp.WSMsgType.BINARY:
            if streams is None:
                await websocket.send_bytes(message.data)
        elif message.type in {aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
            return


def _dsh_log_identity(value: object) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:12]


def _dsh_worker_log_identity(target: DshProxyTarget) -> str:
    """Identify an upstream without logging URL credentials, paths or queries."""

    upstream = urlsplit(target.base_url)
    host = re.sub(r"[^A-Za-z0-9.:-]", "_", upstream.hostname or "unknown")[:128]
    return f"{host}:{_dsh_log_identity(target.base_url)}"


def _dsh_connection_failure_reason(error: Exception) -> str:
    if isinstance(error, asyncio.TimeoutError):
        return "timeout"
    if isinstance(error, aiohttp.WSServerHandshakeError):
        return "handshake-rejected"
    if isinstance(error, aiohttp.ServerDisconnectedError):
        return "server-disconnected"
    if isinstance(error, aiohttp.ClientConnectorError):
        return "connect-failed"
    if isinstance(error, aiohttp.ClientConnectionError):
        return "connection-lost"
    if isinstance(error, RuntimeError) and str(error) == 'Cannot call "send" once a close message has been sent.':
        return "send-after-close"
    return "stream-error"


async def _connect_proxy_websocket(
    websocket: WebSocket,
    connect: Coroutine[object, object, aiohttp.ClientWebSocketResponse],
) -> Optional[aiohttp.ClientWebSocketResponse]:
    """Withdraw the upstream handshake when its browser has already left."""

    async def disconnected() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return

    candidate = asyncio.create_task(connect)
    peer = asyncio.create_task(disconnected())
    handed_off = False
    try:
        done, _ = await asyncio.wait({candidate, peer}, return_when=asyncio.FIRST_COMPLETED)
        if peer in done:
            await peer
            # Complete the ASGI handshake even when the peer left first; a bare
            # return makes Uvicorn send a 500 to the already closed transport.
            await websocket.close(code=1000)
            return None
        upstream = await candidate
        handed_off = True
        return upstream
    finally:
        for task in (candidate, peer):
            if not task.done():
                task.cancel()
        await asyncio.gather(candidate, peer, return_exceptions=True)
        if not handed_off and not candidate.cancelled() and candidate.exception() is None:
            await candidate.result().close()


async def _proxy_websocket(
    websocket: WebSocket,
    path: str,
    user,
    *,
    context: Optional[DshChatContext] = None,
    streams: Optional[ScopedStreams] = None,
    target: Optional[DshProxyTarget] = None,
    workspace_user=None,
) -> None:
    if context is None or path.strip("/") != "api/remote.mux":
        await websocket.close(code=1008, reason="DSH Remote requires an owned chat")
        return
    try:
        wire_version = browser_wire_version(websocket.query_params.get(DSH_WIRE_QUERY))
    except ValueError as error:
        await websocket.close(code=1002, reason=str(error))
        return
    if streams is None:
        streams = ScopedStreams(
            lambda item: _scoped_session_allowed(context, item), context.workspace_root,
            access_snapshot=lambda: scoped_access_baseline(_dsh_allowed_session_ids(context)),
            subagent_allowed=lambda parent, child, mode: _scoped_subagent_address_allowed(context, parent, child, mode),
            readable=lambda item: _scoped_read_session_allowed(context, item),
            remember_catalog=lambda parent, entries: _remember_dsh_subagent_catalog(context, parent, entries),
            remember_summary=lambda summary: _remember_dsh_subagent_summary(context, summary),
        )
    if target is None:
        target = await _resolve_target(
            websocket,
            user,
            context_id=context.terminal_context_id if context is not None else "default",
            affinity_key=(
                context.harness_session_id if context is not None else str(user.id)
            ),
            agent_session=context.session if context is not None else None,
        )
    session = await _get_proxy_session()
    url = _upstream_url(target, path, websocket.url.query)
    url = re.sub(r"^http://", "ws://", url)
    url = re.sub(r"^https://", "wss://", url)
    offered = [
        value.strip()
        for value in websocket.headers.get("sec-websocket-protocol", "").split(",")
        if value.strip()
    ]
    handshake_started = time.monotonic()
    try:
        upstream = await _connect_proxy_websocket(websocket, asyncio.wait_for(
            session.ws_connect(
                url,
                headers=target.headers,
                protocols=offered,
                autoclose=True,
                autoping=True,
                heartbeat=30,
                max_msg_size=0,
            ),
            timeout=_DSH_WEBSOCKET_HANDSHAKE_TIMEOUT_SECONDS,
        ))
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        if target.direct:
            invalidate_agent_runtime_route(
                target.connection,
                user_id=user.id,
                policy_id=target.policy_id,
                context_id=target.context_id,
            )
        upstream_port = None
        with suppress(ValueError):
            upstream_url = urlsplit(url)
            upstream_port = upstream_url.port
            if upstream_port is None:
                upstream_port = 443 if upstream_url.scheme == "wss" else 80
        log.info(
            "DSH WebSocket upstream unavailable user=%s scope=%s worker=%s "
            "reason=%s error_type=%s status=%s elapsed_ms=%d "
            "phase=webui-to-worker-handshake upstream_port=%s errno=%s",
            _dsh_log_identity(user.id), _dsh_log_identity(context.chat_id),
            _dsh_worker_log_identity(target), _dsh_connection_failure_reason(error),
            type(error).__name__, getattr(error, "status", None),
            round((time.monotonic() - handshake_started) * 1000),
            upstream_port, error.errno if isinstance(error, OSError) else None,
        )
        await websocket.close(code=1013, reason="Conversation runtime is starting")
        return

    if upstream is None:
        return
    try:
        await websocket.accept(subprotocol=upstream.protocol or None)
    except BaseException:
        await upstream.close()
        raise
    workspace_user = user if workspace_user is None else workspace_user
    tasks = {
        asyncio.create_task(
            _client_to_upstream(
                websocket,
                upstream,
                session_id=context.harness_session_id if context is not None else None,
                context=context,
                streams=streams,
                wire_version=wire_version,
                workspace_watch=lambda frame: _watch_executor_workspace(websocket, workspace_user, context, streams, frame),
                workspace_path_authorizer=lambda frame: _scope_workspace_watch_frame(workspace_user, context, frame),
            )
        ),
        asyncio.create_task(
            _upstream_to_client(
                websocket,
                upstream,
                session_id=context.harness_session_id if context is not None else None,
                context=context,
                streams=streams, user_id=str(user.id), user=user, target=target,
                wire_version=wire_version,
            )
        ),
    }
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        # Publish carrier loss before potentially slow stream/worker cleanup.
        if (getattr(websocket, "application_state", None) != WebSocketState.DISCONNECTED
            and getattr(websocket, "client_state", None) != WebSocketState.DISCONNECTED):
            with suppress(AttributeError, RuntimeError, WebSocketDisconnect):
                await websocket.close(code=1013, reason="Conversation connection lost")
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, Exception) and not isinstance(outcome, (WebSocketDisconnect, WebSocketDisconnected)):
                log.warning(
                    "DSH Remote stream failed scope=%s worker=%s reason=%s "
                    "error_type=%s elapsed_ms=%d upstream_close_code=%s",
                    _dsh_log_identity(context.chat_id), _dsh_worker_log_identity(target),
                    _dsh_connection_failure_reason(outcome), type(outcome).__name__,
                    round((time.monotonic() - handshake_started) * 1000),
                    getattr(upstream, "close_code", None),
                )
        for key, owner in tuple(_dsh_event_results.items()):
            if owner is streams:
                _dsh_event_results.pop(key, None)
        await upstream.close()


@router.websocket("/chats/{chat_id}/_wangh/terminal/ws")
async def dsh_chat_terminal_websocket(
    websocket: WebSocket,
    chat_id: str,
) -> None:
    user = await _websocket_user(websocket)
    if user is None:
        await websocket.close(code=4401, reason="Not authenticated")
        return
    try:
        context = _resolve_chat_context(user, chat_id)
        context = await _terminal_execution_context(user, context)
        slot = _terminal_slot(websocket.query_params.get("slot"))
        gpu = _terminal_gpu(websocket.query_params.get("gpu"))
    except HTTPException as error:
        code = 4400 if error.status_code == status.HTTP_400_BAD_REQUEST else 4404
        await websocket.close(code=code, reason=str(error.detail))
        return
    key = _terminal_key(str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu)
    lease = str(websocket.query_params.get("lease") or "")
    terminal_id = _terminal_session_id(
        str(user.id), context.chat_id, context.workspace_root, slot, gpu=gpu
    )
    redis = _terminal_coordination_redis(websocket)
    if not lease or not await _terminal_lease_matches(
        redis, key, terminal_id, lease, "created"
    ):
        await websocket.close(code=4409, reason="Terminal lease expired")
        return

    try:
        target = await _resolve_terminal_target(
            websocket, user, context_id=context.terminal_context_id,
            **({"gpu": True, "existing_only": True} if gpu else {}),
        )
    except (_WorkspaceExecutorIdle, HTTPException):
        await websocket.close(code=1013, reason="Terminal unavailable")
        return
    root = _terminal_target(target)
    url = _upstream_url(root, f"api/terminals/{terminal_id}", "")
    url = re.sub(r"^http://", "ws://", url)
    url = re.sub(r"^https://", "wss://", url)
    if not target.direct:
        url = (
            f"{url}?user_id={quote(workspace_key(str(user.id)), safe='')}"
            f"&context_id={quote(context.terminal_context_id, safe='')}"
        )
    session = await _get_proxy_session()
    upstream = None
    try:
        upstream = await session.ws_connect(
            url,
            headers={**root.headers, "X-Session-Id": terminal_id},
            autoclose=True,
            autoping=True,
            heartbeat=30,
            max_msg_size=0,
        )
        # Direct routes authenticate OpenTerminal itself. Compatibility routes
        # authenticate the Terminals proxy, which performs the container auth.
        await upstream.send_str(
            json.dumps(
                {"type": "auth", "token": _terminal_auth_token(target),
                 **({"resume": True, "cursor": 0, "flow_control": True}
                    if websocket.query_params.get("flow_control") == "true" else {})},
                ensure_ascii=True,
                separators=(",", ":"),
            )
        )
        if not await _attach_terminal_lease(redis, key, terminal_id, lease):
            await upstream.close()
            await websocket.close(code=4409, reason="Terminal lease expired")
            return
        _cancel_terminal_expiry(key)
        await websocket.accept()
        tasks = {
            asyncio.create_task(_client_to_upstream(websocket, upstream,
                input_activity=lambda: _report_execution_activity(
                    websocket, user, context.terminal_context_id, connection=target.connection,
                    **({"gpu": True} if gpu else {})))),
            asyncio.create_task(_upstream_to_client(websocket, upstream)),
            asyncio.create_task(
                _monitor_terminal_lease(websocket, redis, key, terminal_id, lease)
            ),
        }
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as error:
        log.info(
            "Scoped terminal WebSocket unavailable for user %s: %s", user.id, error
        )
        try:
            await websocket.close(code=1013, reason="Terminal is starting")
        except RuntimeError:
            pass
    finally:
        if upstream is not None:
            await upstream.close()
        lock = _terminal_locks.setdefault(key, asyncio.Lock())
        try:
            async with _terminal_permission_lock(websocket, user, context), lock:
                async with _terminal_distributed_lock(redis, terminal_id):
                    if await _terminal_lease_matches(
                        redis,
                        key,
                        terminal_id,
                        lease,
                        "created",
                        "attached",
                    ):
                        _cancel_terminal_expiry(key)
                        await _delete_terminal(target, terminal_id)
                        await _release_terminal_lease(
                            redis, key, terminal_id, lease, "created", "attached"
                        )
        except Exception:
            # A stale or uncoordinated socket must not delete a possibly newer PTY.
            log.warning("Could not release WangH terminal socket", exc_info=True)
        try:
            await websocket.close()
        except RuntimeError:
            pass


@router.websocket("/chats/{chat_id}/{path:path}")
async def dsh_websocket_chat_proxy(
    websocket: WebSocket,
    chat_id: str,
    path: str,
) -> None:
    resolution_started = time.monotonic()
    user = await _websocket_user(websocket)
    if user is None:
        log.info(
            "DSH WebSocket rejected scope=%s reason=%s elapsed_ms=%d",
            _dsh_log_identity(chat_id),
            "authentication-invalid" if websocket.cookies.get("token") else "authentication-missing",
            round((time.monotonic() - resolution_started) * 1000),
        )
        await websocket.close(code=4401, reason="Not authenticated")
        return
    try:
        context = await asyncio.to_thread(_resolve_chat_context, user, chat_id)
    except HTTPException as error:
        log.info(
            "DSH WebSocket rejected user=%s scope=%s reason=context-unavailable "
            "status=%s elapsed_ms=%d",
            _dsh_log_identity(user.id), _dsh_log_identity(chat_id), error.status_code,
            round((time.monotonic() - resolution_started) * 1000),
        )
        await websocket.close(
            code=4404 if error.status_code == 404 else 4409,
            reason=str(error.detail),
        )
        return
    await _proxy_websocket(websocket, path, user, context=context)


__all__ = [
    "DSH_WEB_BASE_PATH",
    "DSH_STATIC_BASE_PATH",
    "close_dsh_web_proxy_sessions",
    "rewrite_dsh_html",
    "router",
]
