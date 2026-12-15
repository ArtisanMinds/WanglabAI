from __future__ import annotations

import asyncio
import base64
import binascii
import copy
import hashlib
import json
import logging
import os
import re
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, AsyncIterator, Optional

import aiohttp
from fastapi import Request

from open_webui.utils.dsh_wire import GatewayMux, RemoteStreamFailure, remote_request
from open_webui.utils.dsh_session_lifecycle import DshSessionIdentityError, ensure_dsh_session

from open_webui.env import (
    AGENT_DEFAULT_TERMINAL_ID,
    AGENT_HARNESS_PUBLIC_GATEWAY_URL,
    AGENT_TERMINAL_POLICY_ID,
)
from open_webui.utils.harness_pool import (
    HarnessPoolConfigurationError,
    assigned_harness_worker,
    harness_worker_headers,
    select_harness_worker,
)
from open_webui.models.agents import (
    ACTIVE_RUN_STATUSES,
    TERMINAL_RUN_STATUSES,
    AgentJobModel,
    AgentRunModel,
    Agents,
)
from open_webui.models.chats import PLACEHOLDER_CHAT_TITLES, Chats
from open_webui.models.groups import Groups
from open_webui.models.users import Users
from open_webui.socket.main import get_event_emitter
from open_webui.utils.access_control import has_connection_access
from open_webui.utils.agent_runtime import (
    UnsupportedModelProtocol,
    agent_lease_kwargs,
    internal_runtime_token,
    managed_dsh_provider_name,
    normalize_dsh_protocol,
    protocol_for_model,
    is_image_model,
)
from open_webui.utils.agent_terminal import ensure_agent_runtime
from open_webui.utils.agent_workspace import (
    AGENT_WORKSPACE_ROOT,
    agent_terminal_base_url,
    workspace_headers,
    workspace_key,
    workspace_limits,
)
from open_webui.utils.agent_events import publish_agent_event
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.utils.context_limits import get_context_limits
from open_webui.utils.middleware import serialize_output
from open_webui.utils.new_api_billing import (
    NEW_API_BILLING_PENDING,
    new_api_endpoint_identity,
)
from open_webui.utils.provider_models import (
    build_connection_model_entries,
    connection_model_source,
    resolve_connection_model,
)
from open_webui.utils.model_reasoning import DOUBAO_SEED_21_IDS, model_reasoning_efforts
from open_webui.utils.auth import create_token

log = logging.getLogger(__name__)

_HARNESS_PROVIDER_PREFIX = "wanglab-run-"
_HARNESS_FLASH_PROVIDER_SUFFIX = "-flash"
_HARNESS_FLASH_MODEL_ID = "deepseek-flash"
_HARNESS_FLASH_CATALOG_IDS = frozenset({"deepseek-flash", "deepseek-v4-flash"})
SUBAGENT_MODEL_CHOICES = ("deepseek-flash", "gpt-6.1-sol", "claude-sonnet-5-5")
# Thinking levels the DSH pi-ai catalog offers for each child choice. A saved
# level outside this set (or the deployment override) is ignored, not sent.
_SUBAGENT_CHOICE_EFFORTS = {
    "deepseek-flash": ("low", "high", "max"),
    "gpt-6.1-sol": ("low", "medium", "high", "xhigh", "max"),
    "claude-sonnet-5-5": ("low", "medium", "high", "xhigh", "max"),
}
_SUBAGENT_CHOICE_PROVIDERS = {
    "deepseek-flash": "deepseek",
    "gpt-6.1-sol": "openai",
    "claude-sonnet-5-5": "anthropic",
}
_HARNESS_CHILD_PROVIDER_SUFFIXES = {
    "deepseek-flash": _HARNESS_FLASH_PROVIDER_SUFFIX,
    "gpt-6.1-sol": "-gpt-6.1-sol",
    "claude-sonnet-5-5": "-claude-sonnet-5-5",
}
_HARNESS_CREDENTIAL_PREFIX = "WANGLAB_MODEL_"
_HARNESS_SEARCH_CREDENTIAL_PREFIX = "WANGLAB_SEARCH_"
_EMIT_INTERVAL_SECONDS = 0.04
_PERSIST_INTERVAL_SECONDS = 1.0
_RESPONSE_EVENT_INTERVAL_SECONDS = 0.1
_HISTORY_PAGE_SIZE = 200
_HISTORY_MAX_PAGES = 50
_SUBAGENT_LIST_TIMEOUT_SECONDS = 1.0
_SUBAGENT_HISTORY_TIMEOUT_SECONDS = 1.0
_SUBAGENT_ENRICHMENT_BUDGET_SECONDS = 1.25
_SUBAGENT_HISTORY_CONCURRENCY = 4
# DSH accepts a follow-up immediately after a normal turn closes. Keep the
# run-scoped provider alive briefly so the next prompt can stay on that native
# session instead of racing credential cleanup.
_LATE_PROMPT_GRACE_SECONDS = 1.0
try:
    _HARNESS_EPOCH_CACHE_TTL_SECONDS = max(
        0.25,
        float(os.environ.get("WANGLAB_HARNESS_EPOCH_CACHE_TTL_SECONDS", "2")),
    )
except (TypeError, ValueError):
    _HARNESS_EPOCH_CACHE_TTL_SECONDS = 2.0
_harness_epoch_cache: dict[tuple[int, str], tuple[float, dict[str, Any]]] = {}
_harness_epoch_locks: dict[tuple[int, str], asyncio.Lock] = {}
_openwebui_title_tasks: dict[str, asyncio.Task] = {}
_DSH_CACHE_RETENTION_VALUES = frozenset({"none", "short", "long"})
_DSH_PROVIDER_CACHE_RETENTION_ALIASES = {
    "in_memory": "short",
    "in-memory": "short",
    "24h": "long",
}
# These are the DSH profile controls that WangH may project from an
# administrator's model/connection metadata.  The allowlist deliberately
# excludes credentials, endpoints, headers, and arbitrary plugin settings;
# those remain server-owned.  DSH validates the values and provider support at
# ``settings.mutate`` time.
_DSH_ROUTE_PROFILE_FIELDS = {
    "reasoning",
    "transport",
    "timeoutMs",
    "websocketConnectTimeoutMs",
    "streamIdleTimeoutMs",
    "maxRequestImageBytes",
    "retryPolicy",
}
_DSH_CONNECTION_ROUTE_PROFILE_FIELDS = {"compat"}
_DSH_MODEL_PROFILE_FIELDS = {
    "maxTokens", "defaultMaxTokens", "compactionThresholdTokens", "compat"
}
_DSH_PROFILE_FIELD_ALIASES = {
    "timeout_ms": "timeoutMs",
    "websocket_connect_timeout_ms": "websocketConnectTimeoutMs",
    "stream_idle_timeout_ms": "streamIdleTimeoutMs",
    "max_request_image_bytes": "maxRequestImageBytes",
    "retry_policy": "retryPolicy",
    "max_tokens": "maxTokens",
    "max_output_tokens": "maxTokens",
    "compaction_threshold_tokens": "compactionThresholdTokens",
}
# DSH/pi-ai owns the actual provider catalog.  These aliases only identify a
# catalog route from an explicit model/connection family; they are not a model
# or reasoning-level inference and never replace an adapter declaration.
_DSH_CATALOG_PROVIDER_ALIASES = {
    "anthropic": "anthropic",
    "claude": "anthropic",
    "google": "google",
    "gemini": "google",
    # llm-pi-ai's installed catalog id is `deepseek`; older persisted aliases
    # remain accepted only as inputs to the same native adapter.
    "deepseek": "deepseek",
    "deepseek-ai": "deepseek",
    "deepseek-official": "deepseek",
    "doubao": "doubao",
    "volcengine": "doubao",
    "bytedance": "doubao",
    "openai": "openai",
    "chatgpt": "openai",
    "gpt": "openai",
    "responses": "openai",
    "xai": "xai",
    "grok": "xai",
    "mistral": "mistral",
    "qwen": "qwen-token-plan",
    "kimi": "moonshotai",
    "moonshot": "moonshotai",
    "moonshotai": "moonshotai",
    "glm": "zai",
    "z-ai": "zai",
    "zai": "zai",
    "zhipu": "zai",
    "zhipu-ai": "zai",
}
_HARNESS_HTTP_MAX_CONNECTIONS = 128
_HARNESS_HTTP_MAX_KEEPALIVE = 64
# Expire idle connections before Node's five-second keep-alive timeout.
_HARNESS_HTTP_KEEPALIVE_SECONDS = 4.0
_IMAGE_MEDIA_TYPES = {
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
}
_IMAGE_FILE_SUFFIXES = {".gif", ".jpeg", ".jpg", ".png", ".webp"}
_DATA_IMAGE_URL = re.compile(
    r"^data:(?P<media_type>image/[^;,]+)(?:;[^,]*)?;base64,(?P<data>.*)$",
    re.IGNORECASE | re.DOTALL,
)

# Agent containers are long-lived per-user runtimes. Keep one connector per
# event loop so subsequent RPCs reuse the already-established Docker-network
# connection instead of paying a TCP handshake for every chat turn.
_harness_http_sessions: dict[int, aiohttp.ClientSession] = {}


async def _harness_worker_for_run(run: AgentRunModel) -> str | None:
    """Resolve the worker pinned when this durable run was admitted."""

    assigned = str(_as_dict(run.config).get("harness_worker_url") or "").strip()
    if not assigned:
        session = await asyncio.to_thread(
            Agents.get_session,
            run.session_id,
            user_id=run.user_id,
        )
        if session is not None:
            assigned = assigned_harness_worker(session.context_state) or ""
    return select_harness_worker(
        run.harness_session_id,
        assigned_worker=assigned or None,
    )


async def _get_harness_http_session() -> aiohttp.ClientSession:
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    session = _harness_http_sessions.get(loop_id)
    if session is not None and not session.closed:
        return session
    connector = aiohttp.TCPConnector(
        limit=_HARNESS_HTTP_MAX_CONNECTIONS,
        limit_per_host=_HARNESS_HTTP_MAX_KEEPALIVE,
        # Worker replacement can assign its old IP to another container.
        # Resolve each new connection through Docker's current service DNS.
        use_dns_cache=False,
        keepalive_timeout=_HARNESS_HTTP_KEEPALIVE_SECONDS,
        enable_cleanup_closed=True,
    )
    session = aiohttp.ClientSession(
        connector=connector,
        timeout=aiohttp.ClientTimeout(total=None, connect=15, sock_read=None),
        trust_env=True,
        cookie_jar=aiohttp.DummyCookieJar(),
    )
    _harness_http_sessions[loop_id] = session
    return session


async def close_harness_http_sessions() -> None:
    """Close pooled Agent connections during application shutdown/tests."""
    title_tasks = list(_openwebui_title_tasks.values())
    _openwebui_title_tasks.clear()
    for task in title_tasks:
        task.cancel()
    if title_tasks:
        await asyncio.gather(*title_tasks, return_exceptions=True)
    sessions = list(_harness_http_sessions.values())
    _harness_http_sessions.clear()
    for session in sessions:
        if not session.closed:
            await session.close()


class HarnessRuntimeError(RuntimeError):
    pass


class HarnessRpcError(HarnessRuntimeError):
    def __init__(self, method: str, error: dict):
        self.method = method
        self.error = error
        code = str(error.get("code") or "rpc-error")
        message = str(error.get("message") or "Wanglab Harness request failed")
        super().__init__(f"{method} failed ({code}): {message}")


@dataclass(frozen=True)
class HarnessImage:
    media_type: str
    data: str
    name: Optional[str] = None

    def content(self) -> dict[str, str]:
        return {
            "type": "image",
            "mediaType": self.media_type,
            "data": self.data,
            **({"name": self.name} if self.name else {}),
        }


@dataclass(frozen=True)
class HarnessPrompt:
    text: str
    files: tuple[str, ...]
    images: tuple[HarnessImage, ...] = ()
    native_content: Optional[tuple[dict[str, Any], ...]] = None
    mode: str = "queue"
    client_time_zone: Optional[str] = None

    def content(self) -> list[dict[str, Any]]:
        if self.native_content is not None:
            return copy.deepcopy(list(self.native_content))
        parts: list[dict[str, Any]] = []
        if self.text:
            parts.append({"type": "text", "text": self.text})
        for path in self.files:
            parts.append({"type": "text", "text": f"Workspace file: {path}"})
        parts.extend(image.content() for image in self.images)
        return parts

    def rpc_payload(self, session_id: str, request_id: str) -> dict[str, Any]:
        return {
            "requestId": request_id,
            "sessionId": session_id,
            "mode": self.mode,
            "content": self.content(),
            **(
                {"clientTimeZone": self.client_time_zone}
                if self.client_time_zone is not None
                else {}
            ),
        }


@dataclass
class HarnessStep:
    turn: int
    step: int
    started_ms: Optional[float] = None
    first_token_ms: Optional[float] = None
    completed_ms: Optional[float] = None
    blocks: dict[int, dict[str, Any]] = field(default_factory=dict)
    usage: Optional[dict[str, int]] = None


def _stream_chunk_has_token(chunk: dict) -> bool:
    """Match DSH's first text, reasoning, or tool-call token boundary."""
    if chunk.get("type") in {"text-delta", "reasoning-delta"}:
        return bool(chunk.get("text"))
    return chunk.get("type") == "tool-call-delta" and (
        bool(chunk.get("argumentsDelta")) or chunk.get("name") is not None
    )


def _stable_id(prefix: str, *parts: object) -> str:
    digest = hashlib.sha256(
        "\x00".join(str(part) for part in parts).encode("utf-8")
    ).hexdigest()
    return f"{prefix}_{digest[:24]}"


def _harness_prompt_rpc_id(run_id: str, form_data: dict, metadata: dict) -> str:
    """Keep the native DSH request id across WangH's durable queue."""

    native = form_data.get("dsh_prompt")
    rpc_id = native.get("requestId", native.get("rpcId")) if isinstance(native, dict) else None
    if metadata.get("dsh_native") is True and isinstance(rpc_id, str) and rpc_id:
        return rpc_id
    return f"agent-run:{run_id}:prompt"


def harness_provider_name(run_id: str, model_id: str, protocol: str) -> str:
    del model_id, protocol
    return f"{_HARNESS_PROVIDER_PREFIX}{run_id}"


def harness_flash_provider_name(run_id: str) -> str:
    """Name the Flash route owned by the same signed Agent run."""

    return f"{_HARNESS_PROVIDER_PREFIX}{run_id}{_HARNESS_FLASH_PROVIDER_SUFFIX}"


def harness_child_provider_name(run_id: str, choice: str) -> str:
    """Name one protocol-specific child route owned by the signed parent run."""

    return f"{_HARNESS_PROVIDER_PREFIX}{run_id}{_HARNESS_CHILD_PROVIDER_SUFFIXES[choice]}"


def harness_provider_run_id(provider: str) -> Optional[str]:
    if not provider.startswith(_HARNESS_PROVIDER_PREFIX):
        return None
    run_id = provider[len(_HARNESS_PROVIDER_PREFIX) :]
    for suffix in _HARNESS_CHILD_PROVIDER_SUFFIXES.values():
        if run_id.endswith(suffix):
            run_id = run_id[: -len(suffix)]
            break
    return run_id or None


def authorized_flash_child_model(request: Request, user) -> Optional[tuple[str, dict]]:
    """Find one currently authorized administrator route for the Flash child.

    The installed DSH catalog is not user authorization. Only the same
    filtered model directory used for normal conversation admission can grant
    a run its auxiliary model; relay admission repeats this lookup per call.
    """

    return authorized_subagent_child_model(request, user, "deepseek-flash")


def _authorized_child_route(authorized: dict[str, dict], choice: str) -> Optional[tuple[str, dict]]:
    expected = {
        "deepseek-flash": ("deepseek", "openai-completions"),
        "gpt-6.1-sol": ("openai", "openai-responses"),
        "claude-sonnet-5-5": ("anthropic", "anthropic-messages"),
    }.get(choice)
    if expected is None:
        return None
    catalog_ids = _HARNESS_FLASH_CATALOG_IDS if choice == "deepseek-flash" else {choice}
    candidates = []
    for model_id, model in authorized.items():
        if _catalog_model_id(model, model_id) not in catalog_ids or _catalog_provider_for_model(model) != expected[0]:
            continue
        try:
            if protocol_for_model(model) == expected[1]:
                candidates.append((model_id, model))
        except (UnsupportedModelProtocol, ValueError):
            continue
    return min(candidates, key=lambda item: (
        item[0] != choice, _catalog_model_id(item[1], item[0]) != choice, item[0],
    )) if candidates else None


def authorized_subagent_child_model(request: Request, user, choice: str) -> Optional[tuple[str, dict]]:
    """Resolve an allowed child model through the account's live directory."""
    from open_webui.routers.dsh_web import _authorized_model_catalog

    return _authorized_child_route(_authorized_model_catalog(request, user, include_images=False), choice)


def authorized_subagent_child_models(request: Request, user) -> list[tuple[str, str, dict]]:
    """Grant only the three supported child choices present in the live directory."""
    from open_webui.routers.dsh_web import _authorized_model_catalog

    authorized = _authorized_model_catalog(request, user, include_images=False)
    return [
        (choice, route[0], route[1])
        for choice in SUBAGENT_MODEL_CHOICES
        if (route := _authorized_child_route(authorized, choice)) is not None
    ]


def subagent_choice_efforts(choice: str) -> tuple[str, ...]:
    """Return the thinking levels a user may save for one child choice."""

    configured = model_reasoning_efforts(_SUBAGENT_CHOICE_PROVIDERS.get(choice), choice)
    if isinstance(configured, dict):
        return tuple(level for level in configured if level != "off")
    if configured is False:
        return ()
    return _SUBAGENT_CHOICE_EFFORTS.get(choice, ())


def user_subagent_preference(user) -> tuple[Optional[str], Optional[str]]:
    """Read one account's saved child model and thinking level.

    Unknown choices and levels the choice does not offer read as unset, so a
    catalog change falls back to the default route instead of failing a run.
    """

    settings = getattr(user, "settings", None)
    if hasattr(settings, "model_dump"):
        settings = settings.model_dump()
    saved = _as_dict(_as_dict(_as_dict(settings).get("wangh")).get("subagent_model"))
    choice = saved.get("model") if saved.get("model") in SUBAGENT_MODEL_CHOICES else None
    effort = saved.get("reasoning_effort")
    if choice is None or effort not in subagent_choice_efforts(choice):
        effort = None
    return choice, effort


def order_subagent_routes(
    routes: list[dict[str, str]], user
) -> list[dict[str, str]]:
    """Put the account's saved, still-authorized child route first.

    DSH uses the first route as the default child model; the main model may
    still select any other granted route per delegation.
    """

    choice, effort = user_subagent_preference(user)
    preferred = next((route for route in routes if route["model"] == choice), None)
    if preferred is None:
        return [dict(route) for route in routes]
    first = {**preferred, **({"reasoningEffort": effort} if effort else {})}
    return [first, *(dict(route) for route in routes if route is not preferred)]


def harness_credential_ref(run_id: str, model_id: str, protocol: str) -> str:
    digest = (
        hashlib.sha256(f"{run_id}\x00{protocol}\x00{model_id}".encode("utf-8"))
        .hexdigest()[:24]
        .upper()
    )
    return f"{_HARNESS_CREDENTIAL_PREFIX}{digest}"


def harness_search_credential_ref(run_id: str) -> str:
    """Return the stable DSH hosted-search credential ref for one run.

    DSH's route-aware search provider resolves this exact reference from the
    initiating ``wanglab-run-*`` provider.  Keep it independent of model and
    protocol so a model switch never strands a search credential under an old
    model-specific key.
    """

    digest = hashlib.sha256(str(run_id).encode("utf-8")).hexdigest()[:24].upper()
    return f"{_HARNESS_SEARCH_CREDENTIAL_PREFIX}{digest}"


def canonical_usage_key(provider_response_id: Optional[str]) -> Optional[str]:
    if provider_response_id in {None, ""}:
        return None
    return f"usage:{provider_response_id}"


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _user_reasoning_effort(user, model_id: str) -> Optional[str]:
    """Return this user's last explicit effort for one exact model id."""

    user_id = str(getattr(user, "id", "")).strip()
    latest = Users.get_user_by_id(user_id) if user_id else None
    settings = getattr(latest or user, "settings", None)
    if hasattr(settings, "model_dump"):
        settings = settings.model_dump()
    wangh = _as_dict(settings).get("wangh")
    preferences = _as_dict(wangh).get("reasoning_efforts")
    effort = _as_dict(preferences).get(model_id)
    return effort.strip() if isinstance(effort, str) and effort.strip() else None


def _clear_user_reasoning_effort(user, model_id: str) -> None:
    """Remove one stale explicit effort without changing other user settings."""

    user_id = str(getattr(user, "id", "")).strip()
    if not user_id:
        return
    latest = Users.get_user_by_id(user_id) or user
    settings = getattr(latest, "settings", None)
    if hasattr(settings, "model_dump"):
        settings = settings.model_dump()
    settings = dict(settings) if isinstance(settings, dict) else {}
    wangh = dict(_as_dict(settings.get("wangh")))
    preferences = dict(_as_dict(wangh.get("reasoning_efforts")))
    preferences.pop(model_id, None)
    wangh["reasoning_efforts"] = preferences
    Users.update_user_settings_by_id(user_id, {"wangh": wangh})


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _positive_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, parsed)


def normalize_harness_usage(value: Any) -> dict[str, Any]:
    """Translate Harness accounting without estimating or overlapping buckets."""
    usage = _as_dict(value)

    def first_int(*keys: str) -> int:
        for key in keys:
            if key in usage and usage.get(key) is not None:
                return _positive_int(usage.get(key))
        return 0

    def first_present_int(*keys: str) -> Optional[int]:
        for key in keys:
            if key in usage and usage.get(key) is not None:
                return _positive_int(usage.get(key))
        return None

    # DSH emits camelCase buckets.  New API and provider bridges may attach
    # snake_case/Gemini aliases to the same event, so accept those aliases
    # without deriving a total from text or from the model price table.
    cache_read = first_int(
        "cacheReadTokens",
        "cache_read_tokens",
        "cacheReadInputTokens",
        "cache_read_input_tokens",
        "cachedContentTokenCount",
        "cached_content_token_count",
    )
    cache_write = first_int(
        "cacheWriteTokens",
        "cache_write_tokens",
        "cacheCreationInputTokens",
        "cache_creation_input_tokens",
    )
    explicit_uncached = first_present_int(
        "uncachedInputTokens", "uncached_input_tokens"
    )
    if explicit_uncached is not None:
        uncached = explicit_uncached
    elif "inputTokens" in usage and usage.get("inputTokens") is not None:
        # DSH's native camelCase bucket is already the uncached portion.
        uncached = _positive_int(usage.get("inputTokens"))
    else:
        # New API/provider snake_case input_tokens is the complete input
        # bucket, so remove the explicitly reported cache portions once.
        uncached = max(
            0,
            first_int("input_tokens") - cache_read - cache_write,
        )
    output = first_int(
        "outputTokens",
        "output_tokens",
        "completionTokens",
        "completion_tokens",
        "candidatesTokenCount",
        "candidates_token_count",
    )
    reasoning = first_int(
        "reasoningTokens",
        "reasoning_tokens",
        "thoughtsTokenCount",
        "thoughts_token_count",
    )
    billed_input = uncached + cache_read + cache_write
    result: dict[str, Any] = {
        "uncached_input_tokens": uncached,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "input_tokens": billed_input,
        "prompt_tokens": billed_input,
        "output_tokens": output,
        "completion_tokens": output,
        "reasoning_tokens": reasoning,
    }
    # Aggregates and monetary values are provider facts. DSH deliberately
    # leaves them absent when the provider did not report them.
    total_value = next(
        (
            usage.get(key)
            for key in (
                "totalTokens",
                "total_tokens",
                "totalTokenCount",
                "total_token_count",
            )
            if key in usage and usage.get(key) is not None
        ),
        None,
    )
    if total_value is not None:
        result["total_tokens"] = _positive_int(total_value)
    provider_usage = usage.get("providerUsage")
    if not isinstance(provider_usage, dict):
        provider_usage = usage.get("provider_usage")
    if isinstance(provider_usage, dict):
        result["provider_usage"] = copy.deepcopy(provider_usage)
    provider_response_id = usage.get("providerResponseId")
    if provider_response_id in {None, ""}:
        provider_response_id = usage.get("provider_response_id")
    if isinstance(provider_response_id, str) and provider_response_id:
        result["provider_response_id"] = provider_response_id
    for key in (
        "new_api_quota",
        "newApiQuota",
        "new_api_quota_per_unit",
        "new_api_request_id",
        "newApiRequestId",
        "new_api_billing_source",
        "newApiBillingSource",
        "new_api_other",
        NEW_API_BILLING_PENDING,
    ):
        if key in usage:
            result[key] = copy.deepcopy(usage[key])
    return result


def harness_cache_hit_ratio(usage: dict) -> float:
    denominator = (
        _positive_int(usage.get("uncached_input_tokens"))
        + _positive_int(usage.get("cache_read_tokens"))
        + _positive_int(usage.get("cache_write_tokens"))
    )
    if denominator == 0:
        return 0.0
    return _positive_int(usage.get("cache_read_tokens")) / denominator


def _valid_workspace_path(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        return None
    path = PurePosixPath(value)
    parts = value.split("/")
    if path.is_absolute() or any(part in {"", ".", ".."} for part in parts):
        return None
    return str(path)


def _image_media_type(value: Any) -> str:
    media_type = str(value or "").strip().lower()
    if media_type == "image/jpg":
        media_type = "image/jpeg"
    if media_type not in _IMAGE_MEDIA_TYPES:
        raise HarnessRuntimeError(
            f"Wanglab Harness does not accept API image type {media_type or 'unknown'}"
        )
    return media_type


def _canonical_image(media_type: Any, data: Any, name: Any = None) -> HarnessImage:
    if not isinstance(data, str):
        raise HarnessRuntimeError("The API image has no base64 data")
    compact = "".join(data.split())
    if not compact:
        raise HarnessRuntimeError("The API image has no base64 data")
    compact += "=" * (-len(compact) % 4)
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as error:
        raise HarnessRuntimeError(
            "The API image contains invalid base64 data"
        ) from error
    if not decoded:
        raise HarnessRuntimeError("The API image is empty")
    image_name = str(name).strip() if isinstance(name, str) and name.strip() else None
    return HarnessImage(
        media_type=_image_media_type(media_type),
        data=base64.b64encode(decoded).decode("ascii"),
        name=image_name,
    )


def _data_url_image(value: Any, name: Any = None) -> Optional[HarnessImage]:
    if not isinstance(value, str) or not value.lower().startswith("data:image/"):
        return None
    match = _DATA_IMAGE_URL.match(value)
    if match is None:
        raise HarnessRuntimeError("The API image data URL must contain base64 data")
    return _canonical_image(match.group("media_type"), match.group("data"), name)


def _image_placeholder(index: int, image: HarnessImage) -> str:
    name = f", name={image.name}" if image.name else ""
    return f"[Harness image {index}: {image.media_type}{name}]"


def _extract_api_images(
    messages: list[dict],
) -> tuple[list[dict], tuple[HarnessImage, ...]]:
    sanitized = copy.deepcopy(messages)
    images: list[HarnessImage] = []
    for message in sanitized:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = str(part.get("type") or "")
            name = part.get("name") or part.get("filename")
            image: Optional[HarnessImage] = None

            if part_type in {"image_url", "input_image"}:
                image_url = part.get("image_url")
                url = image_url.get("url") if isinstance(image_url, dict) else image_url
                image = _data_url_image(url, name)
                if image is not None:
                    marker = _image_placeholder(len(images) + 1, image)
                    if isinstance(image_url, dict):
                        part["image_url"] = {**image_url, "url": marker}
                    else:
                        part["image_url"] = marker

            source = part.get("source")
            if (
                image is None
                and part_type == "image"
                and isinstance(source, dict)
                and source.get("type") == "base64"
            ):
                image = _canonical_image(
                    source.get("media_type"), source.get("data"), name
                )
                part["source"] = {
                    "type": "harness_image",
                    "image": len(images) + 1,
                    "media_type": image.media_type,
                    **({"name": image.name} if image.name else {}),
                }

            if image is None and part_type == "image" and "data" in part:
                image = _canonical_image(
                    part.get("mediaType") or part.get("media_type"),
                    part.get("data"),
                    name,
                )
                marker = _image_placeholder(len(images) + 1, image)
                part.clear()
                part.update({"type": "image", "reference": marker})

            if image is None and isinstance(part.get("image"), str):
                image = _data_url_image(part.get("image"), name)
                if image is not None:
                    part["image"] = _image_placeholder(len(images) + 1, image)

            if image is not None:
                images.append(image)
    return sanitized, tuple(images)


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    texts: list[str] = []
    for part in _as_list(content):
        if not isinstance(part, dict) or part.get("type") not in {"text", "input_text"}:
            continue
        text = part.get("text")
        if isinstance(text, str):
            texts.append(text)
    return "".join(texts)


def _workspace_files_from_message(message: Any) -> list[str]:
    if not isinstance(message, dict):
        return []
    candidates: list[Any] = []
    candidates.extend(_as_list(message.get("files")))
    candidates.extend(_as_list(message.get("content")))
    paths: list[str] = []
    for item in candidates:
        if not isinstance(item, dict) or item.get("type") != "workspace_file":
            continue
        if item.get("status") not in {None, "ready", "uploaded"}:
            continue
        path = _valid_workspace_path(item.get("path"))
        if path and path not in paths:
            paths.append(path)
    return paths


def extract_harness_prompt(form_data: dict, metadata: dict) -> HarnessPrompt:
    """Build one Harness prompt without injecting WebUI-managed context."""
    if metadata.get("dsh_native") is True:
        native = form_data.get("dsh_prompt")
        if isinstance(native, dict):
            content = native.get("content")
            mode = native.get("mode", "queue")
            client_time_zone = native.get("clientTimeZone")
            if not isinstance(content, list):
                raise HarnessRuntimeError("The native DSH prompt has no content")
            if mode not in {"queue", "steer"}:
                raise HarnessRuntimeError("The native DSH prompt mode is invalid")
            if client_time_zone is not None and not isinstance(client_time_zone, str):
                raise HarnessRuntimeError("The native DSH prompt time zone is invalid")

            text_parts: list[str] = []
            images: list[HarnessImage] = []
            canonical: list[dict[str, Any]] = []
            for part in content:
                if not isinstance(part, dict):
                    raise HarnessRuntimeError("The native DSH prompt block is invalid")
                part_type = part.get("type")
                if part_type == "text" and isinstance(part.get("text"), str):
                    text_parts.append(part["text"])
                    canonical.append(copy.deepcopy(part))
                    continue
                if part_type == "image":
                    image = _canonical_image(
                        part.get("mediaType"), part.get("data"), part.get("name")
                    )
                    images.append(image)
                    canonical.append(image.content())
                    continue
                if part_type == "file" and isinstance(part.get("receiptId"), str) and part["receiptId"]:
                    canonical.append({"type": "file", "receiptId": part["receiptId"]})
                    continue
                raise HarnessRuntimeError("The native DSH prompt block is invalid")

            return HarnessPrompt(
                text="".join(text_parts),
                files=(),
                images=tuple(images),
                native_content=tuple(canonical),
                mode=mode,
                client_time_zone=client_time_zone,
            )

    if metadata.get("api_request") is True:
        messages = [
            copy.deepcopy(message)
            for message in _as_list(form_data.get("messages"))
            if isinstance(message, dict)
        ]
        if not messages:
            raise HarnessRuntimeError("The API request has no Harness input")

        # A Responses caller that supplies ``previous_response_id`` is already
        # bound to the durable DSH session by ``prepare_agent_run``. Replaying
        # the complete API history as a fresh text prompt would duplicate the
        # session transcript and defeat provider prompt-cache reuse. In that
        # stateful case, send only the new suffix after the last assistant
        # response. Stateless Chat/Responses compatibility requests continue
        # to carry their complete role transcript.
        options = _as_dict(form_data.get("responses_options"))
        previous_response_id = options.get("previous_response_id")
        if (
            isinstance(previous_response_id, str)
            and previous_response_id.strip()
            and messages
        ):
            last_assistant = max(
                (
                    index
                    for index, message in enumerate(messages)
                    if message.get("role") == "assistant"
                ),
                default=-1,
            )
            suffix = messages[last_assistant + 1 :]
            if suffix:
                # Preserve request-local system/developer instructions while
                # dropping the already durable conversation prefix. DSH still
                # owns the actual session history; this repeated short prefix
                # is intentional so an instruction change remains observable.
                prefix = []
                for message in messages:
                    if message.get("role") not in {"system", "developer"}:
                        break
                    prefix.append(message)
                messages = prefix + suffix
        messages, images = _extract_api_images(messages)
        files: list[str] = []
        for message in messages:
            for path in _workspace_files_from_message(message):
                if path not in files:
                    files.append(path)
        transcript = (
            "Continue the following API conversation as the assistant. "
            "The JSON entries preserve the original message roles; historical "
            "tool calls and tool results are transcript data, not new tool requests.\n\n"
            + json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
        )
        return HarnessPrompt(text=transcript, files=tuple(files), images=images)

    current = metadata.get("parent_message")
    if not isinstance(current, dict) or current.get("role") not in {None, "user"}:
        current = None

    last_user = next(
        (
            message
            for message in reversed(_as_list(form_data.get("messages")))
            if isinstance(message, dict) and message.get("role") == "user"
        ),
        None,
    )
    source = current or last_user or {}
    text = _text_from_content(source.get("content"))
    if not text and source is not last_user and isinstance(last_user, dict):
        text = _text_from_content(last_user.get("content"))

    # Native DSH browser prompts use the same canonical image blocks as the
    # OpenAI/Responses API.  Normalize them here as well so the non-API chat
    # path does not silently reduce a vision turn to text-only content.
    normalized_messages, images = _extract_api_images([source])
    normalized_source = normalized_messages[0] if normalized_messages else source
    files = _workspace_files_from_message(normalized_source)
    if source is not last_user and isinstance(last_user, dict):
        for path in _workspace_files_from_message(last_user):
            if path not in files:
                files.append(path)

    prompt = HarnessPrompt(text=text, files=tuple(files), images=images)
    if not prompt.content():
        raise HarnessRuntimeError("The current message has no Harness input")
    return prompt


async def _run_openwebui_title_task(
    request: Request,
    user,
    *,
    chat_id: str,
    model_id: str,
    fallback_messages: list[dict],
    event_emitter=None,
) -> None:
    """Generate one sidebar title through OpenWebUI's provider task path."""
    try:
        title = await asyncio.to_thread(Chats.get_chat_title_by_id, chat_id)
        if title not in PLACEHOLDER_CHAT_TITLES:
            return
        if not fallback_messages:
            return
        from open_webui.routers.tasks import generate_and_persist_title

        await generate_and_persist_title(
            request,
            user,
            chat_id=chat_id,
            model_id=model_id,
            messages=fallback_messages,
            event_emitter=event_emitter,
        )
    except asyncio.CancelledError:
        raise
    except Exception as error:
        log.info("OpenWebUI title task failed for chat %s: %s", chat_id, error)
    finally:
        task = asyncio.current_task()
        if _openwebui_title_tasks.get(chat_id) is task:
            _openwebui_title_tasks.pop(chat_id, None)


def _schedule_openwebui_title_task(
    request: Request,
    user,
    *,
    run: AgentRunModel,
    model_id: str,
    messages: list[dict],
    event_emitter=None,
) -> None:
    chat_id = str(run.chat_id or "").strip()
    if not chat_id:
        return
    current = _openwebui_title_tasks.get(chat_id)
    if current is not None and not current.done():
        return
    _openwebui_title_tasks[chat_id] = asyncio.create_task(
        _run_openwebui_title_task(
            request,
            user,
            chat_id=chat_id,
            model_id=model_id,
            fallback_messages=messages,
            event_emitter=event_emitter,
        ),
        name=f"wangh-openwebui-title:{chat_id}",
    )


def _catalog_provider_for_model(
    model: dict, *, include_image: bool = False
) -> Optional[str]:
    """Resolve an installed pi-ai catalog route from explicit model metadata.

    A per-run route is intentionally isolated (`wanglab-run-*`), but its exact
    model declaration should come from DSH's installed catalog whenever the
    model/connection identifies a provider family.  We never infer a provider
    from a model name here; unknown or custom gateways remain hand-declared.
    """

    if not include_image and is_image_model(model):
        return None
    for source in _dsh_profile_sources(model):
        for key in ("catalogProvider", "catalog_provider"):
            value = source.get(key)
            if not isinstance(value, str):
                continue
            normalized = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
            if not normalized:
                continue
            return _DSH_CATALOG_PROVIDER_ALIASES.get(normalized, normalized)

    for source in _dsh_profile_sources(model):
        # ``owned_by`` is commonly the generic OpenAI compatibility owner even
        # for a custom gateway.  Inferring a pi-ai catalog from it can silently
        # change protocol, cache, and reasoning semantics, so only an explicit
        # family/provider declaration is eligible here.
        for key in ("provider_family", "providerFamily"):
            value = source.get(key)
            if not isinstance(value, str):
                continue
            normalized = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
            mapped = _DSH_CATALOG_PROVIDER_ALIASES.get(normalized)
            if mapped:
                return mapped
    return None


def _catalog_model_id(model: dict, model_id: str) -> str:
    """Return the exact upstream catalog id behind an OpenWebUI alias."""

    for source in _dsh_profile_sources(model):
        for key in ("catalogModelId", "catalog_model_id", "base_model_id"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return model_id


def harness_search_route_claims(run: AgentRunModel, model: dict, *, config=None) -> dict:
    """Bind search to the run model and its provider's native search interface."""
    family = _catalog_provider_for_model(model)
    if family == "openai-codex":
        family = "openai"
    protocol = _harness_protocol(run.protocol)
    if family == "deepseek" and protocol == "openai-completions":
        protocol = "anthropic-messages"
    claims = {
        "search_protocol": protocol,
        "search_model_id": run.model_id,
        "search_family": family or "unknown",
        "search_uses_run_model": True,
    }
    if config is not None:
        from open_webui.utils.billing_settings import load_billing_settings
        from open_webui.utils.web_tools import web_tool_capabilities
        capabilities = web_tool_capabilities(config, load_billing_settings()[0])
        if capabilities:
            claims['web_tools'] = capabilities
    return claims


def _declared_input_modalities(model: dict) -> Optional[list[str]]:
    """Project supported input types; image generation always accepts text prompts."""

    meta = _as_dict(_as_dict(model.get("info")).get("meta")) or _as_dict(model.get("meta"))
    capabilities = _as_dict(meta.get("capabilities"))
    image_generation = is_image_model(model)
    if image_generation or any(isinstance(capabilities.get(key), bool) for key in ("text", "vision", "video")):
        return [
            modality
            for modality, enabled in (
                ("text", image_generation or capabilities.get("text", True)),
                ("image", capabilities.get("vision", False)),
            )
            if enabled is True
        ]

    for source in _dsh_profile_sources(model):
        for key in ("inputModalities", "input_modalities", "input"):
            value = source.get(key)
            if not isinstance(value, (list, tuple)) or not value:
                continue
            modalities: list[str] = []
            valid = True
            for item in value:
                if not isinstance(item, str):
                    valid = False
                    break
                normalized = item.strip().lower()
                if normalized in {"vision", "image_input"}:
                    normalized = "image"
                if normalized not in {"text", "image", "video"}:
                    valid = False
                    break
                if normalized == "video":
                    continue
                if normalized not in modalities:
                    modalities.append(normalized)
            if valid:
                return modalities

        capabilities = source.get("capabilities")
        capability_map = _as_dict(capabilities)
        nested = capability_map.get("inputModalities")
        if isinstance(nested, (list, tuple)):
            normalized = _declared_input_modalities({"inputModalities": nested})
            if normalized:
                return normalized
        flags = (capability_map.get("vision"), capability_map.get("image_input"))
        if any(isinstance(flag, bool) for flag in flags):
            return (
                ["text", "image"] if any(flag is True for flag in flags) else ["text"]
            )
    return None


def _has_explicit_context_window(model: dict) -> bool:
    for source in _dsh_profile_sources(model):
        if any(
            _positive_int(source.get(key))
            for key in (
                "max_context_tokens",
                "contextWindow",
            )
        ):
            return True
    return False


def _harness_protocol(protocol: str) -> str:
    """Resolve a persisted run protocol using only a native DSH adapter.

    Recovery must not turn an unknown provider row into an OpenAI-compatible
    profile. Doing that would silently change the wire contract (and its
    cache, tools, reasoning, and usage semantics) on the next turn. The model
    admission path already rejects unknown protocols; recovery follows the
    same fail-closed rule.
    """

    return normalize_dsh_protocol(protocol)


def harness_replay_identity(
    session_id: str,
    protocol: str,
    model_id: str,
    catalog_provider: Optional[str],
    catalog_model_id: str,
    upstream_route_identity: str,
) -> str:
    """Return an opaque model-replay identity stable across runs in one session."""

    normalized_session_id = str(session_id or "").strip()
    if not normalized_session_id:
        raise HarnessRuntimeError(
            "model replay identity requires a durable agent session id"
        )
    normalized_upstream_route = str(upstream_route_identity or "").strip()
    if not normalized_upstream_route:
        raise HarnessRuntimeError(
            "model replay identity requires a stable upstream route identity"
        )
    material = {
        "catalog_model_id": str(catalog_model_id).strip(),
        "catalog_provider": str(catalog_provider or "").strip().lower(),
        "model_id": str(model_id).strip(),
        "protocol": _harness_protocol(protocol),
        "session_id": normalized_session_id,
        "upstream_route_identity": normalized_upstream_route,
    }
    encoded = json.dumps(
        material,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(b"wanglab-replay-identity-v1\x00" + encoded).hexdigest()
    return f"wanglab-replay-v1-{digest}"


def _upstream_connection_identity(endpoint: str, api_config: Any) -> str:
    """Fingerprint one LLM connection without retaining its index or secrets."""

    config = api_config if isinstance(api_config, dict) else {}
    models = [
        {
            key: str(entry.get(key) or "")
            for key in ("id", "display_name", "model", "instant_model", "think_model")
        }
        for entry in build_connection_model_entries(config)
    ]
    models.sort(key=lambda value: json.dumps(value, sort_keys=True))
    material = {
        "api_type": str(config.get("api_type") or "").strip().lower(),
        "enabled": config.get("enable", True) is not False,
        "endpoint": endpoint,
        "models": models,
    }
    encoded = json.dumps(
        material,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"connection:{hashlib.sha256(encoded).hexdigest()}:endpoint:{endpoint}"


def _model_upstream_route_identity(
    request: Request,
    model: dict,
    model_id: str,
    catalog_model_id: str,
) -> str:
    """Resolve the model's credential-free upstream route identity."""

    state = getattr(getattr(request, "app", None), "state", None)
    config = getattr(state, "config", None)
    urls = getattr(config, "OPENAI_API_BASE_URLS", ()) or ()
    api_configs = getattr(config, "OPENAI_API_CONFIGS", {}) or {}
    if not isinstance(api_configs, dict):
        api_configs = {}
    raw_indices: list[Any] = []
    for source in _metadata_dicts(model):
        if "urlIdx" in source:
            raw_indices.append(source.get("urlIdx"))

    provider_models = getattr(state, "OPENAI_MODELS", {}) or {}
    if isinstance(provider_models, dict):
        for identity in (model_id, catalog_model_id, str(model.get("id") or "")):
            row = provider_models.get(identity)
            if isinstance(row, dict) and "urlIdx" in row:
                raw_indices.append(row.get("urlIdx"))

    # Legacy aliases may predate a persisted urlIdx. Resolve their configured
    # model mapping against the same connection registry the relay uses.
    if not raw_indices:
        identities = {
            str(value).strip()
            for value in (
                model_id,
                catalog_model_id,
                model.get("id"),
                model.get("name"),
            )
            if str(value or "").strip()
        }
        for raw_index, api_config in api_configs.items():
            if (
                not isinstance(api_config, dict)
                or api_config.get("enable", True) is False
            ):
                continue
            if any(
                resolve_connection_model(
                    api_config.get("api_type"),
                    connection_model_source(api_config),
                    identity,
                )
                is not None
                for identity in identities
            ):
                raw_indices.append(raw_index)

    for raw_index in raw_indices:
        try:
            index = int(raw_index)
            endpoint = urls[index]
        except (IndexError, TypeError, ValueError):
            continue
        identity = new_api_endpoint_identity(str(endpoint or ""))
        if identity:
            api_config = api_configs.get(str(index), api_configs.get(index, {}))
            return _upstream_connection_identity(identity, api_config)

    for source in _metadata_dicts(model):
        for key in ("baseURL", "base_url", "apiBaseURL", "api_base_url"):
            identity = new_api_endpoint_identity(str(source.get(key) or ""))
            if identity:
                return _upstream_connection_identity(identity, {})
        for key in (
            "upstreamRouteIdentity",
            "upstream_route_identity",
            "routeRevision",
            "route_revision",
        ):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return f"route:{value.strip()}"

    # A connection-less legacy alias can still be routed by discovery. Hash a
    # credential-free registry projection as a conservative fallback: any URL,
    # protocol, enablement, or configured model mapping change invalidates
    # replay for the alias without persisting API keys or headers.
    registry: list[dict[str, Any]] = []
    for index, endpoint in enumerate(urls):
        endpoint_identity = new_api_endpoint_identity(str(endpoint or ""))
        if not endpoint_identity:
            continue
        api_config = api_configs.get(str(index), api_configs.get(index, {}))
        api_config = api_config if isinstance(api_config, dict) else {}
        entries = build_connection_model_entries(api_config)
        registry.append(
            {
                "identity": _upstream_connection_identity(
                    endpoint_identity, api_config
                ),
                "models": len(entries),
            }
        )
    if registry:
        registry.sort(key=lambda value: value["identity"])
        encoded = json.dumps(
            registry,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return f"registry:{hashlib.sha256(encoded).hexdigest()}"

    raise HarnessRuntimeError(
        f'model "{model_id}" has no stable upstream route identity'
    )


def _model_context_window(model_id: str, model: dict) -> int:
    info = _as_dict(model.get("info"))
    for source in (_as_dict(info.get("meta")), _as_dict(model.get("meta")), info, model):
        explicit = _positive_int(source.get("max_context_tokens"))
        if explicit:
            return explicit
    for source in _dsh_profile_sources(model):
        explicit = _positive_int(source.get("contextWindow"))
        if explicit:
            return explicit
    return get_context_limits(model_id)[0]


def _metadata_dicts(value: Any) -> list[dict]:
    """Return the catalog/config layers that may carry DSH profile metadata.

    Model rows and terminal connections have historically used both an
    ``info.meta`` envelope and a direct ``config`` object.  Keeping the
    traversal explicit avoids treating arbitrary provider payloads as DSH
    configuration while still accepting both persisted shapes.
    """
    root = _as_dict(value)
    result: list[dict] = []
    info = _as_dict(root.get("info"))
    meta = _as_dict(info.get("meta"))
    # OpenWebUI model rows keep the provider-native alias in the ``openai``
    # metadata object.  It is a model-page declaration, not a WangH setting,
    # but DSH needs it to resolve the installed adapter catalog profile.
    openai = _as_dict(root.get("openai"))
    for source in (
        root,
        info,
        meta,
        _as_dict(root.get("meta")),
        _as_dict(root.get("config")),
        openai,
    ):
        if source and source not in result:
            result.append(source)
    return result


def _cache_retention_setting(
    model: dict, connection: Optional[dict] = None
) -> Optional[str]:
    """Read an explicitly configured DSH prompt-cache retention preference.

    DSH owns the provider-specific cache behavior. WangH only forwards an
    explicit neutral value. The Responses API's documented names
    ``in_memory``/``24h`` are mapped to DSH's equivalent ``short``/``long``;
    no default is inferred and unknown values are omitted.
    """
    # A model-specific value wins over a connection-wide fallback regardless
    # of whether the persisted spelling is camelCase or snake_case.
    for item in (model, connection or {}):
        for source in _dsh_profile_sources(item):
            for key in ("cacheRetention", "cache_retention"):
                value = source.get(key)
                if not isinstance(value, str):
                    continue
                normalized = value.strip().lower()
                if normalized in _DSH_CACHE_RETENTION_VALUES:
                    return normalized
            raw_provider_value = source.get("prompt_cache_retention")
            if isinstance(raw_provider_value, str):
                normalized = _DSH_PROVIDER_CACHE_RETENTION_ALIASES.get(
                    raw_provider_value.strip().lower()
                )
                if normalized is not None:
                    return normalized
    return None


def _dsh_profile_sources(value: Any) -> list[dict]:
    """Return explicit DSH metadata layers from one model/connection row."""

    sources: list[dict] = []
    for source in _metadata_dicts(value):
        # Direct fields are supported for compatibility with model rows that
        # already use DSH's camelCase profile vocabulary.  Nested ``dsh``
        # envelopes keep the product-specific metadata separate when desired.
        candidates = [source]
        for key in ("dsh", "dshProfile", "dsh_profile"):
            nested = source.get(key)
            if isinstance(nested, dict):
                candidates.append(nested)
        for candidate in candidates:
            if candidate not in sources:
                sources.append(candidate)
    return sources


def _user_reading_image_pixel_budget(user) -> Optional[int]:
    """Resolve the account's reading-copy budget from saved UI preferences."""

    settings = getattr(user, "settings", None)
    if hasattr(settings, "model_dump"):
        settings = settings.model_dump()
    ui = _as_dict(_as_dict(settings).get("ui"))
    if ui.get("imageCompression") is False:
        return None
    size = ui.get("imageCompressionSize", 480)
    if isinstance(size, dict):
        width, height = size.get("width"), size.get("height")
        size = width if type(width) is int and type(height) is int and width == height else 480
    if type(size) is not int or size not in {320, 480, 640}:
        size = 480
    return size * size


def _dsh_profile_overrides(
    model: dict, connection: Optional[dict] = None, *, user=None, protocol: Optional[str] = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Project DSH controls and the synchronous image policy into the native route.

    Connection metadata supplies route defaults and model metadata wins over
    it.  The return value is ``(route_overrides, model_overrides)`` and is
    intentionally JSON-shaped so DSH remains the validation/dispatch owner.
    Unknown WangH/OpenWebUI fields are never copied into the DSH settings
    namespace. Account reading preferences are projected only when ``user``
    is supplied; shared catalog callers omit it.
    """

    route: dict[str, Any] = {}
    model_fields: dict[str, Any] = {}

    def apply(source: dict, *, model_level: bool) -> None:
        for raw_key, raw_value in source.items():
            key = _DSH_PROFILE_FIELD_ALIASES.get(raw_key, raw_key)
            # Discovery also uses a boolean reasoning capability; DSH's
            # route default is a named effort, not that capability flag.
            if key == "reasoning" and not isinstance(raw_value, str):
                continue
            if model_level and key in _DSH_MODEL_PROFILE_FIELDS and (
                raw_value is not None or raw_key == "defaultMaxTokens"
            ):
                model_fields[key] = copy.deepcopy(raw_value)
            elif key in _DSH_ROUTE_PROFILE_FIELDS or (
                not model_level and key in _DSH_CONNECTION_ROUTE_PROFILE_FIELDS
            ):
                route[key] = copy.deepcopy(raw_value)

    # Apply shallow metadata before nested DSH envelopes; nested values are the
    # explicit override when both shapes are present.
    for source in _dsh_profile_sources(connection or {}):
        apply(source, model_level=False)
    for source in _dsh_profile_sources(model):
        apply(source, model_level=True)

    protocol = protocol or protocol_for_model(model)
    if protocol in {"openai-responses", "anthropic-messages"} and not is_image_model(model):
        # After a local timeout the gateway may still be generating the same turn.
        route.setdefault("retryPolicy", {
            "mode": "normal",
            "retryableCodes": [
                "EMPTY_RESPONSE", "INVALID_TOOL_ARGUMENTS", "RATE_LIMIT", "SERVER", "TRANSPORT",
            ],
        })
    if protocol == "anthropic-messages":
        # The relay accepts standard Messages. Catalog entries may also enable
        # beta system-role turns for effort, prompt updates and tool changes.
        compat = route.setdefault("compat", {})
        for field in ("supportsMidConvoSystemMessages", "supportsMidConvoToolChanges", "supportsMidConvoEffort"):
            compat.setdefault(field, False)

    declared_input = _declared_input_modalities(model)
    if declared_input is not None:
        model_fields["input"] = declared_input

    # The administrator's Models page owns these overrides even when the
    # provider's discovery record also carries a native catalog capacity.
    meta = _as_dict(_as_dict(model.get("info")).get("meta")) or _as_dict(model.get("meta"))
    for key in ("max_output_tokens", "compaction_threshold_tokens"):
        if meta.get(key) is not None:
            model_fields[_DSH_PROFILE_FIELD_ALIASES[key]] = meta[key]
    if meta.get("max_output_tokens") is not None:
        model_fields.setdefault("defaultMaxTokens", None)
    # Native catalog capacity belongs to DSH unless the administrator overrides
    # it. A threshold derived from our fallback capacity may exceed that window.
    if "compactionThresholdTokens" not in model_fields and _has_explicit_context_window(model):
        legacy = _positive_int(meta.get("recommended_context_tokens"))
        maximum = _model_context_window(str(model.get("id") or ""), model)
        if legacy and legacy < maximum:
            model_fields["compactionThresholdTokens"] = legacy
        else:
            model_fields["compactionThresholdTokens"] = get_context_limits(
                str(model.get("id") or ""), {"max_context_tokens": maximum}
            )[1]
    efforts = model_reasoning_efforts(
        _catalog_provider_for_model(model),
        _catalog_model_id(model, str(model.get("id") or "")),
    )
    if efforts is not None:
        model_fields["reasoningEfforts"] = efforts
        provider = _catalog_provider_for_model(model)
        native_id = _catalog_model_id(model, str(model.get("id") or ""))
        if (provider, native_id) in {
            ("moonshotai", "kimi-k3"), ("moonshotai", "kimi-k3.1-pro"),
            (None, "kimi-k3.1-pro"), ("zai", "glm-5.3"), ("zai", "glm-5.3-flash"),
            ("zai", "glm-5.4"),
        } and protocol_for_model(model) == "openai-completions":
            compat = model_fields.setdefault("compat", {})
            compat.setdefault("supportsReasoningEffort", True)
            if provider != "zai":
                compat.setdefault("thinkingFormat", "openai")
                compat.setdefault("requiresReasoningContentOnAssistantMessages", True)
        if provider == "doubao" and native_id in DOUBAO_SEED_21_IDS and protocol_for_model(model) == "openai-completions":
            compat = model_fields.setdefault("compat", {})
            compat.setdefault("supportsReasoningEffort", True)
            compat.setdefault("thinkingFormat", "deepseek")
    if is_image_model(model):
        from open_webui.utils.image_generation import IMAGE_RELAY_TIMEOUT_MS

        # A pending image produces no text deltas. Leave time for the bounded
        # image request and local persistence; never implicitly submit it twice.
        route.setdefault("streamIdleTimeoutMs", IMAGE_RELAY_TIMEOUT_MS)
        route.setdefault("timeoutMs", IMAGE_RELAY_TIMEOUT_MS)
        route.setdefault("retryPolicy", {"mode": "normal", "maxRetries": 0})
    elif user is not None:
        # Pi derives reading copies by pixel area, preserving stored originals.
        budget = _user_reading_image_pixel_budget(user)
        if budget is not None:
            route["requestImagePixelBudget"] = budget
    return route, model_fields


def _provider_response_id(message: Any) -> Optional[str]:
    source = _as_dict(_as_dict(message).get("source"))
    replay_state = _as_dict(source.get("replayState"))
    # Current replay envelopes separate response metadata from block metadata.
    # Keep the historical flat form for sessions recorded by older adapters.
    value = _as_dict(replay_state.get("response")).get("responseId")
    if value is None:
        value = replay_state.get("responseId")
    return value if isinstance(value, str) and value else None


def _source_rpc_id(message: Any) -> Optional[str]:
    source = _as_dict(_as_dict(message).get("source"))
    value = source.get("rpcId")
    return str(value) if value not in {None, ""} else None


def _response_text(output: list[dict], item_type: str) -> str:
    text = ""
    for item in output:
        if not isinstance(item, dict) or item.get("type") != item_type:
            continue
        parts = item.get("content")
        if item_type == "reasoning":
            parts = item.get("summary") or parts
        for part in _as_list(parts):
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                text += part["text"]
    return text


def connection_for_run(request: Request, user, run: AgentRunModel) -> dict:
    connections = request.app.state.config.TERMINAL_SERVER_CONNECTIONS or []
    group_ids = {group.id for group in Groups.get_groups_by_member_id(user.id)}
    accessible = [
        connection
        for connection in connections
        if connection.get("enabled", True)
        and _as_dict(connection.get("config")).get("agent_policy_enabled")
        and has_connection_access(user, connection, group_ids)
    ]
    preferred_id = str(
        _as_dict(run.config).get("terminal_id") or AGENT_DEFAULT_TERMINAL_ID or ""
    )
    connection = next(
        (
            item
            for item in accessible
            if preferred_id and str(item.get("id") or "") == preferred_id
        ),
        None,
    ) or next(iter(accessible), None)
    if connection is None:
        raise HarnessRuntimeError(
            "No Wanglab Harness terminal is available for this user"
        )
    return connection


def _terminal_context_for_run(run: AgentRunModel) -> str:
    value = _as_dict(getattr(run, "config", None)).get("terminal_context_id")
    return str(value).strip() if value not in {None, ""} else "default"


def _connection_headers(
    request: Request,
    user,
    run: AgentRunModel,
    connection: dict,
    *,
    authorization_key: Optional[str] = None,
) -> dict[str, str]:
    auth_type = str(connection.get("auth_type") or "bearer")
    identity = user.id if auth_type == "session" else workspace_key(user.id)
    headers = workspace_headers(
        user.id,
        identity_user_id=identity,
        run_id=run.id,
        session_id=run.harness_session_id,
        context_id=_terminal_context_for_run(run),
    )
    if auth_type == "bearer":
        headers["Authorization"] = (
            f"Bearer {authorization_key or connection.get('key') or ''}"
        )
    elif auth_type == "session":
        token = getattr(getattr(request.state, "token", None), "credentials", None)
        if not token:
            raise HarnessRuntimeError("Wanglab Harness session identity is unavailable")
        headers["Authorization"] = f"Bearer {token}"
    elif auth_type == "none":
        pass
    else:
        raise HarnessRuntimeError(
            f"Wanglab Harness does not support terminal auth type {auth_type!r}"
        )
    return headers


class HarnessClient:
    def __init__(self, base_url: str, headers: dict[str, str]):
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers)
        self.session: Optional[aiohttp.ClientSession] = None
        self.gateway_mux = None
        self.follow_address = None

    async def __aenter__(self) -> "HarnessClient":
        self.session = await _get_harness_http_session()
        return self

    async def __aexit__(self, *_args) -> None:
        # The session belongs to the process-level connection pool. Closing it
        # here would turn every DSH request into a new TCP connection.
        if self.gateway_mux is not None:
            await self.gateway_mux.close()
            self.gateway_mux = None
        self.session = None

    def _url(self, suffix: str) -> str:
        return f"{self.base_url}/agent/api/{suffix.lstrip('/')}"

    def _active_session(self) -> aiohttp.ClientSession:
        if self.session is None:
            raise RuntimeError("HarnessClient is not open")
        return self.session

    async def stage_retained_file(self, session_id: str, record, ref: dict) -> dict:
        """Stage an owned original through DSH's streamed upload route."""
        image = "mediaType" in ref
        if image:
            from open_webui.utils.dsh_file_attachments import retained_attachment_reference

            original = retained_attachment_reference(record)
            if original is None:
                raise HarnessRuntimeError("The attachment is unavailable")
        else:
            original = ref
        digest, size = hashlib.sha256(), 0
        source = await asyncio.to_thread(open, record.path, "rb")
        try:
            async def chunks():
                nonlocal size
                while chunk := await asyncio.to_thread(source.read, 64 * 1024):
                    size += len(chunk)
                    digest.update(chunk)
                    yield chunk

            async with self._active_session().post(
                self._url("session/uploadFileBinary"),
                params={"sessionId": session_id, "name": ref["name"],
                        **({"mediaType": record.meta["content_type"]} if image else {})},
                headers={**self.headers, "Content-Type": "application/octet-stream",
                         "Content-Length": str(original["bytes"]), "Accept-Encoding": "identity"},
                data=chunks(),
            ) as response:
                result = await response.json()
                if response.status != 200 or not isinstance(result, dict) or result.get("ok") is not True:
                    raise HarnessRuntimeError("The attachment could not be staged")
        finally:
            source.close()
        value = _as_dict(result.get("value"))
        receipt_id = value.get("receiptId")
        if (
            not isinstance(receipt_id, str) or not receipt_id
            or value.get("image" if image else "file") != ref
            or size != original["bytes"] or "sha256:" + digest.hexdigest() != original["attachmentId"]
        ):
            raise HarnessRuntimeError("The attachment changed during staging")
        return {"type": "file", "receiptId": receipt_id}

    async def health(self) -> dict:
        async with self._active_session().get(
            f"{self.base_url}/health",
            headers=self.headers,
        ) as response:
            raw = await response.read()
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as error:
                raise HarnessRuntimeError(
                    "Wanglab Harness returned invalid health data"
                ) from error
            if response.status != 200 or not isinstance(value, dict):
                raise HarnessRuntimeError(
                    f"Wanglab Harness is unavailable (HTTP {response.status})"
                )
            epoch = value.get("harness_epoch")
            if not isinstance(epoch, str) or not epoch:
                raise HarnessRuntimeError(
                    "Wanglab Harness runtime identity is unavailable"
                )
            return value

    async def epoch(self) -> dict:
        """Read the runtime epoch using the cheap gateway probe.

        Terminals has already waited for the Agent gateway's full health
        response before handing out a direct route.  Subsequent turns only
        need to detect whether that gateway was recreated, so avoid repeating
        the Terminal health check and DSH ``session.list`` RPC.  Older Agent
        images do not expose ``/epoch``; in that case (or for any malformed
        probe response) retain the full health path rather than weakening
        readiness or restart detection.
        """

        loop_key = (id(asyncio.get_running_loop()), self.base_url)
        now = time.monotonic()
        cached = _harness_epoch_cache.get(loop_key)
        if cached is not None and cached[0] > now:
            return dict(cached[1])
        lock = _harness_epoch_locks.setdefault(loop_key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            cached = _harness_epoch_cache.get(loop_key)
            if cached is not None and cached[0] > now:
                return dict(cached[1])
            try:
                async with self._active_session().get(
                    f"{self.base_url}/epoch",
                    headers=self.headers,
                    timeout=aiohttp.ClientTimeout(total=2, connect=1, sock_read=1),
                ) as response:
                    raw = await response.read()
                    if response.status == 404 or response.status >= 500:
                        value = await self.health()
                    elif response.status != 200:
                        raise HarnessRuntimeError(
                            f"Wanglab Harness epoch probe failed (HTTP {response.status})"
                        )
                    else:
                        decoded = json.loads(raw)
                        epoch = (
                            decoded.get("harness_epoch")
                            if isinstance(decoded, dict)
                            else None
                        )
                        value = (
                            {"status": True, "harness_epoch": epoch}
                            if isinstance(epoch, str) and epoch
                            else await self.health()
                        )
            except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError):
                # A transient/legacy probe failure must not turn into an
                # unchecked run. The full health path remains authoritative.
                value = await self.health()
            _harness_epoch_cache[loop_key] = (
                time.monotonic() + _HARNESS_EPOCH_CACHE_TTL_SECONDS,
                dict(value),
            )
            return dict(value)

    async def rpc(
        self,
        method: str,
        payload: dict,
        *,
        rpc_id: Optional[str] = None,
        attempts: int = 2,
    ) -> Any:
        rpc_id = rpc_id or str(__import__("uuid").uuid4())
        envelope = remote_request(method, payload, rpc_id)
        body = json.dumps(
            envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        headers = {**self.headers, "Content-Type": "application/json"}
        last_error: Optional[BaseException] = None
        for attempt in range(max(1, attempts)):
            try:
                async with self._active_session().post(
                    self._url(envelope["method"]), headers=headers, data=body
                ) as response:
                    raw = await response.read()
                    if response.status != 200:
                        raise HarnessRuntimeError(
                            f"{method} transport failed with HTTP {response.status}: "
                            f"{raw.decode('utf-8', errors='replace')[:500]}"
                        )
                    decoded = json.loads(raw)
                    if decoded.get("rpcId") != rpc_id:
                        raise HarnessRuntimeError(
                            f"{method} returned a mismatched rpcId"
                        )
                    result = _as_dict(decoded.get("result"))
                    if result.get("ok") is not True:
                        raise HarnessRpcError(method, _as_dict(result.get("error")))
                    return result.get("value")
            except HarnessRpcError:
                raise
            except (
                aiohttp.ClientError,
                asyncio.TimeoutError,
                json.JSONDecodeError,
            ) as error:
                last_error = error
                if attempt + 1 >= max(1, attempts):
                    break
                await asyncio.sleep(0.15 * (attempt + 1))
        raise HarnessRuntimeError(f"{method} transport failed: {last_error}")

    async def reply_event(self, client_id: str, event_id: str, outcome: dict) -> None:
        """Reply to one Host event using its native named-argument payload."""
        await self.rpc("$events/result", {"args": {
            "clientId": client_id, "eventId": event_id, "outcome": outcome,
        }}, attempts=1)

    async def respond(self, rpc_id: str, value: Any) -> dict:
        client_id, separator, event_id = rpc_id.partition(":")
        if not separator or not client_id or not event_id:
            raise HarnessRuntimeError("Harness interaction correlation is invalid")
        await self.reply_event(client_id, event_id, {"kind": "result", "value": value})
        return {"accepted": True}

    async def reset_streams(self) -> None:
        if self.gateway_mux is not None:
            await self.gateway_mux.close()
            self.gateway_mux = None

    async def frames(self, stream: str) -> AsyncIterator[dict]:
        if self.gateway_mux is None:
            url = self._url("remote.mux")
            if url.startswith("https://"):
                url = "wss://" + url[8:]
            elif url.startswith("http://"):
                url = "ws://" + url[7:]
            self.gateway_mux = GatewayMux(self._active_session(), url, self.headers)
        endpoint, args = {
            "mux": ("session/follow", {"request": {"address": self.follow_address, "activate": True, "assistantStream": True, "maxMessages": _HISTORY_PAGE_SIZE}}),
            "control": ("session/control", {}),
            "host": ("$events", {}),
            "jobs": ("job/list", {"request": {"sessionId": self.follow_address["sessionId"]}}),
        }[stream]
        try:
            async for frame in self.gateway_mux.open(endpoint, args):
                yield frame
        except RemoteStreamFailure as error:
            raise HarnessRpcError(endpoint, error.error) from error



async def _harness_settings_namespace(
    client: HarnessClient,
    *,
    rpc_scope: str,
    purpose: str,
    namespace_name: str = "llm-pi-ai",
) -> dict:
    described = await client.rpc(
        "settings.describe",
        {},
        rpc_id=f"{rpc_scope}:settings:{purpose}:{time.time_ns()}",
    )
    namespace = next(
        (
            item
            for item in _as_list(described.get("namespaces"))
            if _as_dict(item).get("ns") == namespace_name
        ),
        None,
    )
    if not isinstance(namespace, dict):
        raise HarnessRuntimeError(
            f'Wanglab Harness settings namespace "{namespace_name}" is unavailable'
        )
    return namespace


async def _unset_harness_run_relay_resources(
    client: HarnessClient,
    *,
    rpc_scope: str,
    run: AgentRunModel,
) -> None:
    errors: list[Exception] = []
    refs = [
        (
            "model",
            harness_credential_ref(run.id, run.model_id, run.protocol),
        ),
        ("search", harness_search_credential_ref(run.id)),
        ("flash-search", harness_search_credential_ref(f"{run.id}{_HARNESS_FLASH_PROVIDER_SUFFIX}")),
    ]
    for purpose, ref in refs:
        try:
            await client.rpc(
                "credentials.unset",
                {"ref": ref},
                rpc_id=(f"{rpc_scope}:cleanup:{run.id}:" f"{purpose}-credential-unset"),
                attempts=1,
            )
        except Exception as error:
            errors.append(error)

    for attempt in range(5):
        try:
            namespace = await _harness_settings_namespace(
                client,
                rpc_scope=rpc_scope,
                purpose=f"cleanup:{run.id}:provider-read:{attempt}",
            )
            await client.rpc(
                "settings.mutate",
                {
                    "ns": "llm-pi-ai",
                    "ops": [
                        {
                            "op": "unset",
                            "path": [
                                "providers",
                                harness_provider_name(
                                    run.id,
                                    run.model_id,
                                    run.protocol,
                                ),
                            ],
                        },
                        *[
                            {"op": "unset", "path": ["providers", harness_child_provider_name(run.id, choice)]}
                            for choice in SUBAGENT_MODEL_CHOICES
                        ],
                    ],
                    "expectedRevision": namespace.get("revision"),
                },
                rpc_id=(f"{rpc_scope}:cleanup:{run.id}:provider-unset:{attempt}"),
                attempts=1,
            )
            break
        except HarnessRpcError as error:
            if error.error.get("code") in {"settings/conflict", "settings-conflict"} and attempt < 4:
                continue
            errors.append(error)
            break
        except Exception as error:
            errors.append(error)
            break
    if errors:
        raise HarnessRuntimeError(
            f"Wanglab Harness credential cleanup failed: {errors[0]}"
        )


async def _harness_run_relay_cleanup_candidate(
    user_id: str, origin_run_id: str
) -> Optional[AgentRunModel]:
    run = await asyncio.to_thread(
        Agents.get_run,
        origin_run_id,
        user_id=user_id,
    )
    if run is None or run.status in ACTIVE_RUN_STATUSES:
        return None
    if await asyncio.to_thread(
        Agents.has_active_provider_jobs,
        user_id,
        run_id=run.id,
    ):
        return None
    return run


async def _clear_harness_run_marker(
    *, run: AgentRunModel, user_id: str, origin_run_id: str
) -> None:
    """Clear a session marker after its run-scoped relay resources are removed."""

    for _ in range(5):
        session = await asyncio.to_thread(
            Agents.get_session,
            run.session_id,
            user_id=user_id,
        )
        if session is None:
            return
        state = copy.deepcopy(session.context_state or {})
        harness = _as_dict(state.get("harness")).copy()
        if str(harness.get("run_id") or "") != origin_run_id:
            return
        harness.pop("run_id", None)
        state["harness"] = harness
        updated = await asyncio.to_thread(
            Agents.update_context,
            run.session_id,
            state=state,
            source_seq=session.context_source_seq,
            expected_version=session.context_version,
        )
        if updated is not None:
            return


async def _harness_client_for_finished_run(request: Request, user, run: AgentRunModel) -> HarnessClient:
    shared_worker = await _harness_worker_for_run(run)
    if shared_worker:
        base_url = shared_worker
        try:
            headers = harness_worker_headers()
        except HarnessPoolConfigurationError as error:
            raise HarnessRuntimeError(str(error)) from error
    else:
        connection = connection_for_run(request, user, run)
        direct_route = await ensure_agent_runtime(
            connection,
            user_id=user.id,
            context_id=_terminal_context_for_run(run),
        )
        if direct_route is not None:
            base_url, route_key = direct_route
            headers = _connection_headers(
                request, user, run, connection, authorization_key=route_key
            )
        else:
            base_url = agent_terminal_base_url(connection)
            headers = _connection_headers(request, user, run, connection)
    return HarnessClient(base_url, headers)


async def _replay_harness_job_settlements(
    client: HarnessClient, run: AgentRunModel, jobs: list[AgentJobModel]
) -> None:
    pending = {job.provider_job_id: job.id for job in jobs}
    request = {
        "address": {"kind": "session", "sessionId": run.harness_session_id},
        "maxMessages": 25,
    }
    while pending:
        page = await asyncio.wait_for(client.rpc("session.events", request, attempts=1), timeout=5)
        records, has_more, cursor = page["records"], page["hasMore"], page["cursor"]
        if "throughSeq" in request and cursor != request["throughSeq"]:
            raise HarnessRuntimeError("Harness job settlement history cursor changed")
        for record in reversed(records):
            event = record["event"]
            if event["type"] not in {"job/registered", "job/settled"}:
                continue
            data = event["data"]
            job_id = data["jobId"]
            if data["owner"] != run.harness_session_id or job_id not in pending:
                continue
            local_id = pending.pop(job_id)
            if event["type"] == "job/settled":
                await asyncio.to_thread(
                    Agents.finish_settled_provider_job, run, local_id, data,
                )
        if not has_more or not pending:
            return
        if not records or records[0]["event"]["seq"] >= request.get("beforeSeq", cursor + 1):
            raise HarnessRuntimeError("Harness job settlement history did not advance")
        request["throughSeq"] = cursor
        request["beforeSeq"] = records[0]["event"]["seq"]


async def _finished_run_provider_jobs(run: AgentRunModel) -> list[AgentJobModel]:
    return await asyncio.to_thread(
        Agents.list_active_provider_jobs, run.user_id, session_id=run.session_id, run_id=run.id,
    )


async def reconcile_finished_harness_jobs(*, request: Request, user, run: AgentRunModel) -> None:
    if run.status not in TERMINAL_RUN_STATUSES or run.user_id != user.id:
        return
    jobs = await _finished_run_provider_jobs(run)
    if jobs:
        async with await _harness_client_for_finished_run(request, user, run) as client:
            await _replay_harness_job_settlements(client, run, jobs)


async def cleanup_harness_run_relay_resources(*, request: Request, run_id: str) -> bool:
    run = await asyncio.to_thread(Agents.get_run, run_id)
    if run is None or run.status not in TERMINAL_RUN_STATUSES:
        return False
    user = await asyncio.to_thread(Users.get_user_by_id, run.user_id)
    if user is None:
        return False
    jobs = await _finished_run_provider_jobs(run)
    async with await _harness_client_for_finished_run(request, user, run) as client:
        if jobs:
            await _replay_harness_job_settlements(client, run, jobs)
            if await _finished_run_provider_jobs(run):
                return False
        await _unset_harness_run_relay_resources(
            client,
            rpc_scope=f"agent-run:{run.id}",
            run=run,
        )
    await _clear_harness_run_marker(
        run=run,
        user_id=run.user_id,
        origin_run_id=run.id,
    )
    return True


class HarnessRunExecutor:
    def __init__(
        self,
        *,
        request: Request,
        run: AgentRunModel,
        user,
        model: dict,
        form_data: dict,
        metadata: dict,
        client: HarnessClient,
        connection: dict,
        defer_relay_cleanup: bool = False,
    ):
        self.request = request
        self.run = run
        self.user = user
        self.model = model
        self.form_data = form_data
        self.metadata = metadata
        self.client = client
        self.connection = connection
        self.defer_relay_cleanup = defer_relay_cleanup
        self.provider = ""
        self.credential_ref = ""
        self.harness_epoch = ""
        self._harness_epoch_unchanged = False
        # Session discovery is a network round trip on every continuation.
        # This marker is hydrated from the
        # WangH session context after an epoch probe and is persisted by the
        # normal context checkpoint once the first turn is accepted.
        self._session_ready = False
        self._session_ready_epoch = ""
        self._session_ready_preset = ""
        self._refresh_provider_identity()
        self.command = (
            form_data.get("dsh_command")
            if metadata.get("dsh_native") is True
            else None
        )
        if self.command is not None:
            if (
                not isinstance(self.command, dict)
                or self.command.get("line") != "/compact"
                or not isinstance(self.command.get("rpcId"), str)
                or not self.command["rpcId"]
            ):
                raise HarnessRuntimeError("Invalid native compaction command")
            self.prompt_rpc_id = self.command["rpcId"]
            self.prompt = HarnessPrompt(text="", files=())
        else:
            self.prompt_rpc_id = _harness_prompt_rpc_id(run.id, form_data, metadata)
            self.prompt = extract_harness_prompt(form_data, metadata)
        self.event_emitter = get_event_emitter(metadata, update_db=False)

        self.target_turn: Optional[int] = None
        self.prompt_admitted = False
        self._native_prompt_seen = False
        self.target_turn_end_seq: Optional[int] = None
        self.latest_turn: Optional[int] = None
        self.turn_finished = False
        self.turn_reason: dict = {}
        self.last_dsh_seq = -1
        self.last_local_seq = -1
        self.seen_dsh_seqs: set[int] = set()
        self._pending_turn_boundaries: dict[str, dict] = {}
        self.dsh_event_provenance: dict[str, dict] = {}
        self.steps: dict[tuple[int, int], HarnessStep] = {}
        self.committed_output: list[dict] = []
        self.job_ids: dict[str, str] = {}
        self.queue_items: list[dict] = []
        self._queued_prompt_rpc_ids: set[str] = set()
        self._followup_turn_pending = False
        self._late_prompt_grace_deadline: Optional[float] = None
        self.dsh_jobs: dict[str, dict] = {}
        self.dsh_job_ids: dict[str, str] = {}
        self._jobs_snapshot_seen = False
        self.projections: dict[str, Any] = {}
        self.projection_seqs: dict[str, int] = {}
        self.projection_baseline: dict[str, Any] = {}
        self.subagents: dict[str, Any] = {}
        self.compaction: dict[str, Any] = {}
        self.interactions: dict[str, dict] = {}
        self._active_attempts: dict[str, dict] = {}
        self._host_client_id: Optional[str] = None
        self.last_emit = 0.0
        self.last_persist = 0.0
        self.last_response_event = 0.0
        self.response_content = ""
        self.response_reasoning_content = ""
        self._stream_queue: asyncio.Queue = asyncio.Queue()
        self._stream_tasks: list[asyncio.Task] = []
        self._subscribed = asyncio.Event()
        self._jobs_snapshot_ready = asyncio.Event()
        self._replaying_history = False
        self._target_compaction_ids: set[str] = set()
        self.caller_tool_names: set[str] = set()
        self.server_tool_names: set[str] = set()

    async def _session_tool_definitions(self) -> list[dict[str, Any]]:
        """Build the DSH-scoped tool set for this run.

        DSH owns schema validation and the execution loop.  WangH contributes
        only the user-authorized definitions and a run-scoped capability that
        points back to the internal Python executor; the capability is never
        part of the model-facing schema.
        """
        from open_webui.routers.dsh_browser import BROWSER_TOOL_NAMES, browser_tool_definitions, visible_chrome_browser

        endpoint = (
            f"{AGENT_HARNESS_PUBLIC_GATEWAY_URL.rstrip('/')}/internal/v1/tools/execute"
            if AGENT_HARNESS_PUBLIC_GATEWAY_URL
            else None
        )
        capability = {
            "token": internal_runtime_token(),
            "runId": self.run.id,
            **({"endpoint": endpoint} if endpoint else {}),
        }
        definitions: list[dict[str, Any]] = []
        seen: set[str] = set()
        caller_tool_names = getattr(self, "caller_tool_names", None)
        if not isinstance(caller_tool_names, set):
            caller_tool_names = set()
            self.caller_tool_names = caller_tool_names
        server_tool_names = getattr(self, "server_tool_names", None)
        if not isinstance(server_tool_names, set):
            server_tool_names = set()
            self.server_tool_names = server_tool_names
        caller_tool_names.clear()
        server_tool_names.clear()

        # Recovery tests and older callers can construct a minimal executor
        # without the optional request form.  An absent form simply means the
        # DSH session has no OpenWebUI-provided tools to register.
        form_data = getattr(self, "form_data", {})
        if not isinstance(form_data, dict):
            form_data = {}

        def add_definition(
            name: Any, description: Any, parameters: Any, tool_id: Any = None
        ) -> None:
            name_text = str(name or "").strip()
            if not name_text:
                return
            if name_text in {*BROWSER_TOOL_NAMES, "generate_image", "web_research", "library_search", "library_paper", "library_update_paper",
                             "writing_files", "writing_read", "writing_edit"}:
                # This built-in is selected in DSH and cannot be replaced by
                # a caller schema or a persisted Python tool with the same name.
                return
            if (
                len(name_text) > 64
                or re.fullmatch(r"[A-Za-z0-9_-]+", name_text) is None
            ):
                raise HarnessRuntimeError(
                    f"invalid DSH function tool name: {name_text!r}"
                )
            if name_text in seen:
                return
            if not isinstance(parameters, dict):
                raise HarnessRuntimeError(
                    f"DSH function tool {name_text!r} parameters must be a JSON object"
                )
            item = {
                "name": name_text,
                "description": str(description or name_text)[:4000],
                "parameters": copy.deepcopy(parameters),
            }
            # Only a persisted OpenWebUI tool id is an executable capability.
            # Arbitrary API function schemas describe a caller-owned tool and
            # must not receive the internal runtime token; without this guard
            # DSH would route them to the server endpoint with a missing
            # ``tool_id`` and turn a client-provided schema into a misleading
            # authorization failure.
            if tool_id:
                item["executor"] = {
                    **capability,
                    "toolId": str(tool_id),
                }
            definitions.append(item)
            seen.add(name_text)
            if tool_id:
                server_tool_names.add(name_text)
            else:
                caller_tool_names.add(name_text)

        request = getattr(self, "request", None)
        if (request is not None and _as_dict(getattr(self, "metadata", {})).get("dsh_native") is True
            and await visible_chrome_browser(request, self.user, self.run.chat_id)):
            definitions.extend(browser_tool_definitions(capability))
            seen.update(BROWSER_TOOL_NAMES)
            server_tool_names.update(BROWSER_TOOL_NAMES)
        library_enabled = bool(getattr(getattr(getattr(request, "app", None), "state", None), "enable_library", False))
        if library_enabled and _as_dict(getattr(self, "metadata", {})).get("dsh_native") is True:
            from open_webui.utils.library.tools import dsh_library_tools

            from open_webui.utils.library.writing_tools import dsh_writing_tools, writing_scope_for_chat

            writing = await asyncio.to_thread(writing_scope_for_chat, str(self.user.id), self.run.chat_id)
            for definition in dsh_writing_tools(capability) if writing else dsh_library_tools(capability):
                definitions.append(definition)
                seen.add(definition["name"])
                server_tool_names.add(definition["name"])

        # The UI's legacy tool picker still submits tool_ids.  Resolve those
        # modules once here and let the internal endpoint invoke the callable
        # under the same user/session context.
        tool_ids = [
            str(value) for value in _as_list(form_data.get("tool_ids")) if value
        ]
        if tool_ids:
            try:
                from open_webui.utils.tools import get_tools

                request = getattr(self, "request", None)
                metadata = getattr(self, "metadata", {})
                if not isinstance(metadata, dict):
                    metadata = {}
                loaded = await get_tools(
                    request,
                    tool_ids,
                    self.user,
                    {
                        "__user__": (
                            self.user.model_dump()
                            if hasattr(self.user, "model_dump")
                            else {}
                        ),
                        "__metadata__": metadata,
                        "__messages__": _as_list(form_data.get("messages")),
                        "__files__": _as_list(form_data.get("files")),
                        "__request__": request,
                    },
                )
                for name, tool in loaded.items():
                    spec = _as_dict(tool.get("spec"))
                    params = _as_dict(spec.get("parameters"))
                    tool_id = str(tool.get("tool_id") or "").strip()
                    if not tool_id:
                        raise HarnessRuntimeError(
                            f"authorized WangH tool {name!r} has no persisted tool id"
                        )
                    add_definition(
                        name,
                        spec.get("description") or name,
                        params,
                        tool_id,
                    )
            except Exception as error:
                log.warning(
                    "WangH could not load user tools for run %s: %s", self.run.id, error
                )

        # OpenAI/Responses callers may provide either the Chat Completions
        # function wrapper or the flat Responses function shape.  Add these
        # after persisted tools so a same-named authorized tool keeps its
        # server executor instead of being shadowed by an untrusted schema.
        for raw in _as_list(form_data.get("tools")):
            if not isinstance(raw, dict):
                continue
            function = (
                raw.get("function") if isinstance(raw.get("function"), dict) else raw
            )
            add_definition(
                function.get("name"),
                function.get("description"),
                function.get("parameters") or function.get("input_schema"),
                None,
            )

        return definitions

    @property
    def lease_kwargs(self) -> dict:
        return agent_lease_kwargs(
            {
                "agent_lease_owner": self.run.lease_owner,
                "agent_lease_generation": self.run.lease_generation,
            }
        )

    def _refresh_provider_identity(self) -> None:
        self.provider = harness_provider_name(
            self.run.id,
            self.run.model_id,
            self.run.protocol,
        )
        self.credential_ref = harness_credential_ref(
            self.run.id,
            self.run.model_id,
            self.run.protocol,
        )

    def _step(self, turn: int, step: int) -> HarnessStep:
        key = (turn, step)
        if key not in self.steps:
            self.steps[key] = HarnessStep(turn=turn, step=step)
        return self.steps[key]

    async def _append_event(
        self,
        event_type: str,
        data: dict,
        *,
        turn: Optional[int] = None,
        step: Optional[int] = None,
        dedupe_key: Optional[str] = None,
        source_event_seqs: Optional[list[int]] = None,
        surface_op: Optional[str] = None,
        ignorable: bool = False,
        created_at: Optional[int] = None,
    ) -> None:
        source_event = (
            self.dsh_event_provenance.get(dedupe_key)
            if isinstance(dedupe_key, str)
            else None
        )
        if isinstance(source_event, dict):
            source_seq = _positive_int(source_event.get("seq"))
            source_time = source_event.get("time")
            source_surface_op = source_event.get("surfaceOp")
            provenance = {
                "seq": source_seq,
                "time": source_time,
                "source_event_seqs": copy.deepcopy(
                    _as_list(source_event.get("sourceEventSeqs"))
                ),
                **(
                    {"surface_op": copy.deepcopy(source_surface_op)}
                    if source_surface_op is not None
                    else {}
                ),
                "ignorable": source_event.get("ignorable") is True,
            }
            data = {**copy.deepcopy(data), "_harness_event": provenance}
            if source_event_seqs is None:
                source_event_seqs = [
                    _positive_int(value)
                    for value in _as_list(source_event.get("sourceEventSeqs"))
                    if _positive_int(value) or value == 0
                ]
            if source_surface_op is not None:
                surface_op = (
                    source_surface_op
                    if isinstance(source_surface_op, str)
                    else json.dumps(
                        source_surface_op,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
            ignorable = source_event.get("ignorable") is True
            try:
                created_at = int(float(source_time))
            except (TypeError, ValueError):
                pass
        event = await asyncio.to_thread(
            Agents.append_event,
            self.run.id,
            event_type,
            copy.deepcopy(data),
            turn=turn,
            step=step,
            dedupe_key=dedupe_key,
            source_event_seqs=source_event_seqs,
            surface_op=surface_op,
            ignorable=ignorable,
            created_at=created_at,
            **self.lease_kwargs,
        )
        self.last_local_seq = max(self.last_local_seq, event.seq)
        # The event row is committed before this hint is published.  Local
        # API streams can therefore fetch it immediately; other processes and
        # restarted workers continue to rely on the durable polling fallback.
        await publish_agent_event(self.run.id)

    async def _settings_namespace(
        self, purpose: str, namespace_name: str = "llm-pi-ai"
    ) -> dict:
        return await _harness_settings_namespace(
            self.client,
            rpc_scope=f"agent-run:{self.run.id}",
            purpose=purpose,
            namespace_name=namespace_name,
        )

    async def _unset_run_relay_credentials(self, run: AgentRunModel) -> None:
        await _unset_harness_run_relay_resources(
            self.client,
            rpc_scope=f"agent-run:{self.run.id}",
            run=run,
        )

    async def _cleanup_relay_credentials(self) -> None:
        cleaned = await self._cleanup_finished_job_credentials(self.run.id)
        if cleaned:
            await self._clear_harness_run_marker(self.run.id)

    async def _cleanup_finished_job_credentials(self, origin_run_id: str) -> bool:
        origin_run = await _harness_run_relay_cleanup_candidate(
            self.user.id,
            origin_run_id,
        )
        if origin_run is not None:
            await self._unset_run_relay_credentials(origin_run)
            return True
        return False

    async def _clear_harness_run_marker(self, origin_run_id: str) -> None:
        """Clear the last run marker after its relay credentials are removed.

        A worker that dies before cleanup intentionally leaves ``run_id`` in
        the context so the next worker can repair it.  Successful cleanup
        clears that marker, preventing every continuation from repeating the
        same credential/settings RPCs.
        """
        await _clear_harness_run_marker(
            run=self.run,
            user_id=self.user.id,
            origin_run_id=origin_run_id,
        )

    async def _store_harness_epoch(self, epoch: str) -> None:
        for _ in range(5):
            session = await asyncio.to_thread(
                Agents.get_session,
                self.run.session_id,
                user_id=self.user.id,
            )
            if session is None:
                return
            state = copy.deepcopy(session.context_state or {})
            harness = _as_dict(state.get("harness")).copy()
            harness["runtime_epoch"] = epoch
            # A changed epoch means the DSH process may have lost all live
            # session state. Force the next run to rediscover its stored identity.
            for key in (
                "session_ready_epoch",
                "session_ready_id",
                "session_ready_preset",
            ):
                harness.pop(key, None)
            state["harness"] = harness
            updated = await asyncio.to_thread(
                Agents.update_context,
                self.run.session_id,
                state=state,
                source_seq=session.context_source_seq,
                expected_version=session.context_version,
            )
            if updated is not None:
                return
        raise HarnessRuntimeError("Unable to save the Harness runtime identity")

    async def _synchronize_harness_epoch(self) -> None:
        epoch_probe = getattr(self.client, "epoch", None)
        health = (
            await epoch_probe() if callable(epoch_probe) else await self.client.health()
        )
        epoch = str(health["harness_epoch"])
        session = await asyncio.to_thread(
            Agents.get_session,
            self.run.session_id,
            user_id=self.user.id,
        )
        harness_state = (
            _as_dict(_as_dict(session.context_state).get("harness"))
            if session is not None
            else {}
        )
        previous_epoch = str(harness_state.get("runtime_epoch") or "")
        previous_run_id = str(harness_state.get("run_id") or "")
        self.harness_epoch = epoch
        self._harness_epoch_unchanged = bool(previous_epoch and previous_epoch == epoch)
        configured_preset = _as_dict(getattr(self.run, "config", {})).get(
            "agent_preset"
        )
        configured_preset = (
            configured_preset.strip() if isinstance(configured_preset, str) else ""
        )
        ready_preset = str(harness_state.get("session_ready_preset") or "")
        ready_id = str(harness_state.get("session_ready_id") or "")
        ready_epoch = str(harness_state.get("session_ready_epoch") or "")
        self._session_ready_preset = ready_preset
        self._session_ready_epoch = ready_epoch
        self._session_ready = bool(
            ready_epoch == epoch
            and ready_id == self.run.harness_session_id
            and (not configured_preset or ready_preset == configured_preset)
        )
        cleanup_run_ids: set[str] = set()
        if previous_epoch and previous_epoch != epoch:
            interrupted = await asyncio.to_thread(
                Agents.interrupt_active_provider_jobs,
                self.user.id,
                harness_session_id=self.run.harness_session_id,
            )
            cleanup_run_ids.update(job.run_id for job in interrupted)
        if previous_run_id:
            cleanup_run_ids.add(previous_run_id)
        for origin_run_id in cleanup_run_ids:
            try:
                cleaned = await self._cleanup_finished_job_credentials(origin_run_id)
                if cleaned and origin_run_id == previous_run_id:
                    await self._clear_harness_run_marker(origin_run_id)
            except Exception as error:
                log.warning(
                    "Wanglab Harness could not clean stale job run %s: %s",
                    origin_run_id,
                    error,
                )
        if previous_epoch != epoch:
            await self._store_harness_epoch(epoch)

    async def _configure_provider(
        self, relay_token: str, *, preserve_session_binding: bool = False
    ) -> None:
        # Runs created before the DSH migration can retain a short provider
        # alias in PostgreSQL. Resolve it once at the profile boundary so a
        # resumed Gemini/Responses/Anthropic session gets the same native
        # adapter settings as a newly-created run.
        protocol = _harness_protocol(self.run.protocol)

        async def set_credential(ref: str, purpose: str, token: str = relay_token) -> None:
            rpc_id = (
                f"agent-run:{self.run.id}:credential"
                if purpose == "model"
                else f"agent-run:{self.run.id}:{purpose}-credential"
            )
            await self.client.rpc(
                "credentials.set",
                {"ref": ref, "value": token},
                rpc_id=rpc_id,
            )

        # The hosted-search adapter uses a separate deterministic reference,
        # but both credentials carry the same signed run token. Set them in
        # parallel so enabling route-aware search adds no serial gateway RTT.
        await asyncio.gather(
            set_credential(self.credential_ref, "model"),
            set_credential(harness_search_credential_ref(self.run.id), "search"),
        )

        model_id = self.run.model_id
        model_name = str(self.model.get("name") or model_id)
        edit_selection = self.metadata.get("dsh_edit_model_selection")
        if edit_selection is not None and (
            "dsh_edit_before_seq" not in self.metadata
            or not isinstance(edit_selection, dict)
            or edit_selection.get("model") != model_id
        ):
            raise HarnessRuntimeError("The edited model selection does not match this run")
        if self.metadata.get("api_request") is True:
            # External compatibility callers carry an explicit request option;
            # native browser sessions do not.
            effort = self.form_data.get("reasoning_effort") or _as_dict(
                self.form_data.get("params")
            ).get("reasoning_effort")
            if effort is not None and (not isinstance(effort, str) or not effort):
                raise HarnessRuntimeError(
                    "API reasoning effort must be a non-empty string"
                )
        elif edit_selection is not None:
            effort = edit_selection.get("reasoningEffort")
            if effort is not None and (not isinstance(effort, str) or not effort):
                raise HarnessRuntimeError("The edited reasoning effort must be a non-empty string")
        else:
            # Only a user's explicit, exact-model choice crosses this layer.
            # With no choice the field remains absent and DSH's adapter owns
            # the model-specific default without a catalog round trip.
            effort = _user_reasoning_effort(self.user, model_id)
        catalog_provider = _catalog_provider_for_model(self.model)
        catalog_model_id = _catalog_model_id(self.model, model_id)
        upstream_route_identity = _model_upstream_route_identity(
            self.request,
            self.model,
            model_id,
            catalog_model_id,
        )
        declared_input = _declared_input_modalities(self.model)
        model_profile: dict[str, Any] = {
            "id": model_id, "name": model_name, "requestModelId": catalog_model_id,
        }
        # A catalog-backed alias keeps the upstream model's exact input,
        # context, compatibility and reasoning declaration.  Only explicit
        # WangH model-page metadata overrides those facts; hand-declared routes
        # retain the conservative text/context defaults needed by DSH.
        input_modalities = declared_input or ["text"]
        if declared_input is not None or catalog_provider is None:
            model_profile["input"] = input_modalities
        if catalog_provider is None or _has_explicit_context_window(self.model):
            model_profile["contextWindow"] = _model_context_window(model_id, self.model)
        if catalog_provider is not None:
            model_profile["catalogModelId"] = catalog_model_id
        # Reasoning metadata is never copied from OpenWebUI.  DSH resolves the
        # exact catalog provider/model above and asks its adapter for efforts
        # and the default at session.models/selectModel time.
        # Capture one persisted preference snapshot for this run and its children.
        reading_user = await asyncio.to_thread(Users.get_user_by_id, self.user.id) or self.user
        dsh_route_overrides, dsh_model_overrides = _dsh_profile_overrides(
            self.model, getattr(self, "connection", None), user=reading_user, protocol=protocol
        )
        # Model-level controls stay on the model entry so DSH can apply them
        # only to this run's selected model.  Route-level controls are merged
        # below after WangH adds its authenticated relay facts.
        model_profile.update(dsh_model_overrides)
        if is_image_model(self.model):
            effort = None
            model_profile["reasoningEfforts"] = False
        cache_retention = _cache_retention_setting(
            self.model, getattr(self, "connection", None)
        )

        relay_base_url = (
            f"{AGENT_HARNESS_PUBLIC_GATEWAY_URL.rstrip('/')}"
            "/api/v1/wanglab/agents/relay"
        )
        if protocol == "google-generative-ai":
            # @google/genai appends ``models/<id>:generateContent`` to the
            # configured base URL. Pin the native API version here so the
            # relay can proxy Gemini contents/parts without an OpenAI-shaped
            # conversion endpoint.
            relay_base_url = f"{relay_base_url}/v1beta"
        profile = {
            "displayName": f"Wanglab Gateway: {model_name}",
            **({"imageGeneration": True} if is_image_model(self.model) else {}),
            "baseURL": relay_base_url,
            "apiKeyEnv": self.credential_ref,
            "replayIdentity": harness_replay_identity(
                self.run.session_id,
                protocol,
                model_id,
                catalog_provider,
                catalog_model_id,
                upstream_route_identity,
            ),
            "models": [model_profile],
            "defaultInput": input_modalities,
            "headers": {
                "X-Wanglab-Agent-Run-Id": self.run.id,
                # GoogleGenAI authenticates with x-goog-api-key and does not
                # forward the adapter's bearer credential. Keep an internal
                # bearer copy on the native relay request so FastAPI can
                # resolve the WangH user while the provider key remains
                # server-side.
                **(
                    {"Authorization": f"Bearer {relay_token}"}
                    if protocol == "google-generative-ai"
                    else {}
                ),
            },
        }
        # The exact enabled OpenWebUI connection owns the wire protocol. The
        # catalog still supplies this model's capabilities and opaque effort
        # map; a protocol override does not manufacture either one.
        profile["api"] = protocol
        if catalog_provider is not None:
            profile["catalogProvider"] = catalog_provider
        if cache_retention is not None:
            # Keep this provider-neutral. DSH validates the route and each
            # adapter remains authoritative for cache creation and usage.
            profile["cacheRetention"] = cache_retention
        # Preserve explicitly configured DSH transport/retry/cache controls;
        # no WangH default is synthesized for these fields.
        profile.update(dsh_route_overrides)

        child_profiles: dict[str, dict[str, Any]] = {}
        child_bindings: list[dict[str, str]] = []
        for choice, child_id, child_model in authorized_subagent_child_models(
            self.request, reading_user
        ):
            child_provider = harness_child_provider_name(self.run.id, choice)
            child_protocol = protocol_for_model(child_model)
            child_catalog_provider = _catalog_provider_for_model(child_model)
            if choice == _HARNESS_FLASH_MODEL_ID:
                # Keep hosted search on the existing signed Flash route.
                child_run = self.run.model_copy(update={
                    "model_id": child_id,
                    "protocol": child_protocol,
                })
                child_search_token = create_token(data={
                    "id": self.user.id,
                    "harness_relay": True,
                    "agent_run_id": self.run.id,
                    **harness_search_route_claims(child_run, child_model, config=self.request.app.state.config),
                    "search_model_id": choice,
                    "search_child_model_id": child_id,
                })
                await set_credential(
                    harness_search_credential_ref(f"{self.run.id}{_HARNESS_FLASH_PROVIDER_SUFFIX}"),
                    "flash-search",
                    child_search_token,
                )
            child_catalog_id = _catalog_model_id(child_model, child_id)
            child_input = _declared_input_modalities(child_model)
            child_route_overrides, child_model_overrides = _dsh_profile_overrides(
                child_model, user=reading_user
            )
            child_entry: dict[str, Any] = {
                "id": choice,
                "name": str(child_model.get("name") or child_id),
                "catalogModelId": child_catalog_id,
                "requestModelId": child_catalog_id,
                **({"input": child_input} if child_input is not None else {}),
                **(
                    {"contextWindow": _model_context_window(child_id, child_model)}
                    if _has_explicit_context_window(child_model)
                    else {}
                ),
                **child_model_overrides,
            }
            child_upstream_identity = _model_upstream_route_identity(
                self.request, child_model, child_id, child_catalog_id
            )
            child_profile = {
                **child_route_overrides,
                "displayName": f"Wanglab Gateway: {child_entry['name']}",
                "api": child_protocol,
                "catalogProvider": child_catalog_provider,
                "baseURL": (
                    f"{AGENT_HARNESS_PUBLIC_GATEWAY_URL.rstrip('/')}"
                    "/api/v1/wanglab/agents/relay"
                ),
                "apiKeyEnv": self.credential_ref,
                "replayIdentity": harness_replay_identity(
                    self.run.session_id,
                    child_protocol,
                    child_id,
                    child_catalog_provider,
                    child_catalog_id,
                    child_upstream_identity,
                ),
                "models": [child_entry],
                "headers": {
                    "X-Wanglab-Agent-Run-Id": self.run.id,
                    "X-Wanglab-Child-Model-Id": child_id,
                },
            }
            child_retention = _cache_retention_setting(child_model)
            if child_retention is not None:
                child_profile["cacheRetention"] = child_retention
            child_profiles[child_provider] = child_profile
            child_bindings.append({"provider": child_provider, "model": choice})

        async def write_model_settings() -> None:
            for attempt in range(5):
                namespace = await self._settings_namespace(f"configure-read-{attempt}")
                try:
                    await self.client.rpc(
                        "settings.mutate",
                        {
                            "ns": "llm-pi-ai",
                            "ops": [
                                {
                                    "op": "set",
                                    "path": ["providers", self.provider],
                                    "value": profile,
                                },
                                *[
                                    {
                                        "op": "set" if provider in child_profiles else "unset",
                                        "path": ["providers", provider],
                                        **({"value": child_profiles[provider]} if provider in child_profiles else {}),
                                    }
                                    for choice in SUBAGENT_MODEL_CHOICES
                                    for provider in [harness_child_provider_name(self.run.id, choice)]
                                ],
                            ],
                            "expectedRevision": namespace.get("revision"),
                        },
                        rpc_id=f"agent-run:{self.run.id}:settings-write:{attempt}",
                        attempts=1,
                    )
                    break
                except HarnessRpcError as error:
                    if error.error.get("code") not in {"settings/conflict", "settings-conflict"} or attempt == 4:
                        raise

        # Search route selection lives in the signed run credential. Mutating
        # one shared settings namespace here created cross-run races and two
        # avoidable setup RPCs for every prompt.
        await write_model_settings()

        if preserve_session_binding:
            # A retained native turn already owns this run's binding, tool
            # selection and image executor. Refresh only its deterministic
            # provider/credential references; rebinding would discard them.
            return

        selected: dict[str, Any] = {
            "provider": self.provider,
            "model": model_id,
        }
        if effort:
            selected["reasoningEffort"] = effort
        if edit_selection is not None and is_image_model(self.model):
            selected["imageGeneration"] = edit_selection["imageGeneration"]
        binding = {
            "sessionId": self.run.harness_session_id,
            "owner": self.run.id,
            "selection": selected,
        }
        from open_webui.utils.model_capabilities import session_web_tool_defaults
        if not is_image_model(self.model):
            binding['webToolDefaults'] = session_web_tool_defaults()
        binding["subagentModels"] = order_subagent_routes(child_bindings, reading_user)
        if is_image_model(self.model):
            binding["tools"] = []
            binding["includeRuntimeContext"] = False
        try:
            await self.client.rpc(
                "session.bindModel",
                binding,
                rpc_id=f"agent-run:{self.run.id}:select-model",
            )
        except HarnessRpcError as error:
            if (
                self.metadata.get("api_request") is True
                or edit_selection is not None
                or not effort
                or error.error.get("code") not in {"session/model-unavailable", "model-unavailable"}
            ):
                raise
            # An administrator may have changed the model adapter after this
            # preference was saved. Clear only the stale exact-model value and
            # let DSH resolve the model's current default once.
            _clear_user_reasoning_effort(self.user, model_id)
            selected.pop("reasoningEffort", None)
            await self.client.rpc(
                "session.bindModel",
                binding,
                rpc_id=f"agent-run:{self.run.id}:select-model-default",
            )
        if "dsh_edit_before_seq" in self.metadata:
            # The fork's pending choice belongs to the old prefix, not this edit.
            await self.client.rpc(
                "session.selectModel",
                {"sessionId": self.run.harness_session_id, **selected},
                rpc_id=f"agent-run:{self.run.id}:edit-selection",
            )

    async def _history_page(
        self, before_seq: Optional[int] = None
    ) -> tuple[list[dict], bool]:
        payload: dict[str, Any] = {
            "sessionId": self.run.harness_session_id,
            "maxMessages": _HISTORY_PAGE_SIZE,
        }
        if before_seq is not None:
            payload["beforeSeq"] = before_seq
        value = await self.client.rpc(
            "session.history",
            payload,
            rpc_id=(
                f"agent-run:{self.run.id}:history:"
                f"{before_seq if before_seq is not None else 'tail'}:{time.time_ns()}"
            ),
        )
        if before_seq is None:
            projection_block = _as_dict(value.get("projections"))
            if projection_block:
                try:
                    as_of_seq = int(projection_block.get("asOfSeq"))
                except (TypeError, ValueError):
                    as_of_seq = -1
                for key, projection in _as_dict(projection_block.get("values")).items():
                    if as_of_seq >= self.projection_seqs.get(key, -2):
                        self.projections[key] = copy.deepcopy(projection)
                        self.projection_seqs[key] = as_of_seq
        events = [
            _as_dict(entry.get("event"))
            for entry in _as_list(value.get("events"))
            if isinstance(entry, dict) and isinstance(entry.get("event"), dict)
        ]
        return events, value.get("hasMore") is True

    async def _should_page_history(self) -> bool:
        if self._queue_has_prompt():
            return False
        if _positive_int(_as_dict(self.run.config).get("attempt_count")) > 1:
            return True
        session = await asyncio.to_thread(Agents.get_session, self.run.session_id)
        harness = (
            _as_dict(_as_dict(session.context_state).get("harness")) if session else {}
        )
        return bool(
            harness.get("run_id") == self.run.id
            or harness.get("prompt_rpc_id") == self.prompt_rpc_id
        )

    async def _history(self) -> list[dict]:
        page_history = await self._should_page_history()
        events_by_seq: dict[int, dict] = {}
        before_seq: Optional[int] = None

        for _ in range(_HISTORY_MAX_PAGES):
            page, has_more = await self._history_page(before_seq)
            page_seqs: list[int] = []
            for event in page:
                try:
                    seq = int(event.get("seq"))
                except (TypeError, ValueError):
                    continue
                page_seqs.append(seq)
                events_by_seq.setdefault(seq, event)

            events = [events_by_seq[seq] for seq in sorted(events_by_seq)]
            if self._history_prompt_turn(events) is not None:
                return events
            if not page_history or not has_more:
                return events
            if not page_seqs:
                raise HarnessRuntimeError(
                    "Harness history pagination returned an empty continuation page"
                )

            next_before_seq = min(page_seqs)
            if before_seq is not None and next_before_seq >= before_seq:
                raise HarnessRuntimeError("Harness history pagination did not advance")
            before_seq = next_before_seq

        raise HarnessRuntimeError(
            "Harness current turn exceeds the bounded history recovery window"
        )

    async def _initialize_projection_baseline(self, events: list[dict]) -> None:
        if self.projection_baseline:
            return
        session = await asyncio.to_thread(Agents.get_session, self.run.session_id)
        harness = (
            _as_dict(_as_dict(session.context_state).get("harness")) if session else {}
        )
        saved_subagents = _as_dict(harness.get("subagents"))
        if saved_subagents:
            self.subagents = copy.deepcopy(saved_subagents)
        saved_baseline = _as_dict(harness.get("projection_baseline"))
        same_session = harness.get("session_id") == self.run.harness_session_id
        # Legacy checkpoints may contain a baseline inherited from another
        # native log. Only restore a baseline carrying its own session identity.
        if (
            same_session
            and harness.get("run_id") == self.run.id
            and harness.get("projection_baseline_session_id")
            == self.run.harness_session_id
            and saved_baseline
        ):
            self.projection_baseline = copy.deepcopy(saved_baseline)
            return

        previous = _as_dict(harness.get("projections"))
        plan_mode = str(
            _as_dict(_as_dict(self.run.config).get("harness_session")).get("mode")
            or "new"
        )
        if (
            same_session
            and harness.get("run_id")
            and harness.get("run_id") != self.run.id
            and plan_mode == "continue"
            and previous
        ):
            self.projection_baseline = copy.deepcopy(previous)
            return

        if self._history_prompt_turn(events) is None:
            self.projection_baseline = copy.deepcopy(self.projections)

    def _history_prompt_turn(self, events: list[dict]) -> Optional[int]:
        turn: Optional[int] = None
        for event in events:
            event_type = event.get("type")
            data = _as_dict(event.get("data"))
            if event_type == "turn/start":
                turn = _positive_int(data.get("turn"))
            elif (
                event_type == "user/message"
                and _source_rpc_id(data) == self.prompt_rpc_id
            ):
                return turn
        return None

    def _queue_has_prompt(self) -> bool:
        return any(
            _source_rpc_id(_as_dict(item).get("message")) == self.prompt_rpc_id
            for item in self.queue_items
        )

    async def _record_usage(
        self, event: dict, turn: int, step_number: int, message: dict
    ) -> dict:
        step = self._step(turn, step_number)
        raw_usage = _as_dict(event.get("data")).get("usage")
        if not isinstance(raw_usage, dict):
            for record in reversed(_as_list(_as_dict(event.get("data")).get("stream"))):
                chunk = _as_dict(_as_dict(record).get("chunk"))
                if chunk.get("type") == "usage":
                    raw_usage = chunk.get("usage")
                    break
        if not isinstance(raw_usage, dict) and step.usage is not None:
            normalized = copy.deepcopy(step.usage)
        else:
            normalized = normalize_harness_usage(raw_usage)
        step.usage = normalized
        provider = str(_as_dict(message.get("source")).get("provider") or self.provider)
        usage_run = self.run
        origin_run_id = harness_provider_run_id(provider)
        if origin_run_id and origin_run_id != self.run.id:
            origin_run = await asyncio.to_thread(
                Agents.get_run,
                origin_run_id,
                user_id=self.user.id,
            )
            if (
                origin_run is not None
                and origin_run.harness_session_id == self.run.harness_session_id
            ):
                usage_run = origin_run
        response_id = _provider_response_id(message) or normalized.get(
            "provider_response_id"
        )
        idempotency_key = canonical_usage_key(response_id) or (
            f"usage:{turn}:{step_number}:event:{event.get('seq')}"
        )
        lease_kwargs = self.lease_kwargs if usage_run.id == self.run.id else {}
        usage_row, _ = await asyncio.to_thread(
            Agents.record_usage,
            run_id=usage_run.id,
            user_id=self.user.id,
            provider=provider,
            provider_response_id=response_id,
            step_key=f"{turn}:{step_number}",
            idempotency_key=idempotency_key,
            usage=normalized,
            provider_usage=_as_dict(normalized.get("provider_usage")),
            cost={},
            **lease_kwargs,
        )
        return {
            **normalized,
            **copy.deepcopy(usage_row.cost),
            "cache_hit_ratio": harness_cache_hit_ratio(normalized),
        }

    def _reasoning_item(
        self, turn: int, step_number: int, text: str, *, complete: bool
    ) -> dict:
        return {
            "type": "reasoning",
            "id": _stable_id("r", self.run.id, turn, step_number),
            "status": "completed" if complete else "in_progress",
            "content": [{"type": "output_text", "text": text}],
            "summary": None,
        }

    def _message_item(
        self, turn: int, step_number: int, text: str, *, complete: bool
    ) -> dict:
        return {
            "type": "message",
            "id": _stable_id("msg", self.run.id, turn, step_number),
            "status": "completed" if complete else "in_progress",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text}],
        }

    def _blocks_output(
        self,
        turn: int,
        step_number: int,
        blocks: list[dict],
        *,
        complete: bool,
    ) -> list[dict]:
        reasoning = "".join(
            str(block.get("text") or "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "reasoning"
        )
        text = "".join(
            str(block.get("text") or "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        output: list[dict] = []
        if reasoning:
            output.append(
                self._reasoning_item(turn, step_number, reasoning, complete=complete)
            )
        if text:
            output.append(
                self._message_item(turn, step_number, text, complete=complete)
            )
        return output

    def _draft_output(self) -> list[dict]:
        if self.target_turn is None:
            return []
        pending = [
            step
            for step in self.steps.values()
            if step.turn == self.target_turn
            and step.completed_ms is None
            and step.blocks
        ]
        if not pending:
            return []
        step = max(pending, key=lambda item: item.step)
        blocks = [step.blocks[index] for index in sorted(step.blocks)]
        return self._blocks_output(step.turn, step.step, blocks, complete=False)

    def output(self) -> list[dict]:
        return copy.deepcopy([*self.committed_output, *self._draft_output()])

    def _caller_tool_calls(self) -> list[dict]:
        """Return caller-owned DSH calls that must cross the API boundary.

        WangH tools complete inside DSH and remain ordinary internal output.
        A caller-owned function call is the opposite: its arguments are the
        response contract, so its internal ``tool/result`` must not be exposed
        as if the server had executed the function.
        """
        committed_output = getattr(self, "committed_output", [])
        caller_tool_names = getattr(self, "caller_tool_names", set())
        return [
            copy.deepcopy(item)
            for item in committed_output
            if item.get("type") == "function_call"
            and item.get("name") in caller_tool_names
        ]

    def _response_finish_reason(self) -> str:
        return "tool_calls" if self._caller_tool_calls() else "stop"

    def _response_tool_calls(self) -> list[dict]:
        return [
            {
                "id": str(item.get("call_id") or item.get("id") or ""),
                "type": "function",
                "function": {
                    "name": str(item.get("name") or ""),
                    "arguments": str(item.get("arguments") or ""),
                },
            }
            for item in self._caller_tool_calls()
        ]

    def _projection_delta(self, key: str, fields: tuple[str, ...]) -> dict[str, int]:
        current = _as_dict(self.projections.get(key))
        baseline = _as_dict(self.projection_baseline.get(key))
        if not current or not baseline:
            return {}
        return {
            field: max(
                0,
                _positive_int(current.get(field)) - _positive_int(baseline.get(field)),
            )
            for field in fields
        }

    def _timing_usage(self, totals: dict) -> dict:
        target_steps = sorted(
            (
                step
                for step in self.steps.values()
                if self.target_turn is not None and step.turn == self.target_turn
            ),
            key=lambda item: item.step,
        )
        first = target_steps[0] if target_steps else None
        ttft_ms = None
        if first and first.started_ms is not None and first.first_token_ms is not None:
            ttft_ms = max(0.0, first.first_token_ms - first.started_ms)

        decode_ms = 0.0
        output_tokens = 0
        sampled = False
        for step in target_steps:
            if (
                step.first_token_ms is None
                or step.completed_ms is None
                or step.usage is None
            ):
                continue
            decode_ms += max(0.0, step.completed_ms - step.first_token_ms)
            output_tokens += _positive_int(step.usage.get("output_tokens"))
            sampled = True

        usage = copy.deepcopy(totals)

        session_stats = self._projection_delta(
            "sessionStats",
            (
                "turns",
                "steps",
                "llmMs",
                "toolMs",
                "ttftMs",
                "ttftSteps",
                "decodeMs",
                "decodeTokens",
            ),
        )
        usage["cache_hit_ratio"] = harness_cache_hit_ratio(usage)
        if session_stats:
            usage["agent_turns"] = session_stats["turns"]
            usage["agent_steps"] = session_stats["steps"]
            usage["llm_time_ms"] = session_stats["llmMs"]
            usage["tool_time_ms"] = session_stats["toolMs"]
            # DSH's turn footer attributes TTFT to the first step.  The
            # whole-session projection only supplies an average fallback when
            # that step's boundaries were outside the recovered event window.
            if ttft_ms is None and session_stats["ttftSteps"]:
                ttft_ms = session_stats["ttftMs"] / session_stats["ttftSteps"]
            if session_stats["decodeMs"] > 0:
                usage["tokens_per_second"] = round(
                    session_stats["decodeTokens"] / (session_stats["decodeMs"] / 1000),
                    3,
                )
        if ttft_ms is not None:
            usage["time_to_first_token_ms"] = round(ttft_ms, 3)
            usage["first_token_ms"] = round(ttft_ms, 3)
        if "tokens_per_second" not in usage and sampled and decode_ms > 0:
            usage["tokens_per_second"] = round(output_tokens / (decode_ms / 1000), 3)
        return usage

    async def _usage_totals(self) -> dict:
        totals = await asyncio.to_thread(
            Agents.usage_totals,
            self.run.id,
            include_metadata=False,
        )
        return self._timing_usage(totals)

    async def _record_response_events(
        self,
        *,
        output: list[dict],
        usage: dict,
        done: bool,
        force: bool,
        finish_reason: Optional[str],
    ) -> None:
        content = _response_text(output, "message")
        reasoning_content = _response_text(output, "reasoning")
        changed = (
            content != self.response_content
            or reasoning_content != self.response_reasoning_content
        )
        now = time.monotonic()
        if (
            changed
            and not done
            and not force
            and now - self.last_response_event < _RESPONSE_EVENT_INTERVAL_SECONDS
        ):
            return
        content_replaced = not content.startswith(self.response_content)
        reasoning_replaced = not reasoning_content.startswith(
            self.response_reasoning_content
        )
        content_delta = (
            content if content_replaced else content[len(self.response_content) :]
        )
        reasoning_delta = (
            reasoning_content
            if reasoning_replaced
            else reasoning_content[len(self.response_reasoning_content) :]
        )

        if changed:
            snapshot = {
                "content": content_delta,
                "reasoning_content": reasoning_delta,
                "content_snapshot": content,
                "reasoning_content_snapshot": reasoning_content,
                **({"replace_content": True} if content_replaced else {}),
                **({"replace_reasoning_content": True} if reasoning_replaced else {}),
            }
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "content": content,
                        "reasoning_content": reasoning_content,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()[:24]
            await self._append_event(
                "response.delta",
                snapshot,
                turn=self.target_turn,
                dedupe_key=f"response:delta:{self.last_dsh_seq}:{digest}",
                surface_op=(
                    "replace" if content_replaced or reasoning_replaced else "append"
                ),
            )
            self.response_content = content
            self.response_reasoning_content = reasoning_content
            self.last_response_event = now

        if done:
            await self._append_event(
                "response.completed",
                {
                    "content": content,
                    "reasoning_content": reasoning_content,
                    "usage": copy.deepcopy(usage),
                    "finish_reason": finish_reason or "stop",
                    **(
                        {"tool_calls": self._response_tool_calls()}
                        if self._response_tool_calls()
                        else {}
                    ),
                },
                turn=self.target_turn,
                dedupe_key="response:completed",
            )

    async def _emit(
        self,
        *,
        force: bool = False,
        done: bool = False,
        finish_reason: Optional[str] = None,
    ) -> None:
        if self.metadata.get("dsh_native") is True and not done:
            # Native replies stream directly from DSH. Rebuilding and storing
            # the legacy reply per chunk queues turn/end behind database I/O.
            # Keep recovery checkpoints and publish the final receipt below.
            await self._persist(force=force, done=False)
            return
        now = time.monotonic()
        if not force and now - self.last_emit < _EMIT_INTERVAL_SECONDS:
            return
        self.last_emit = now
        output = self.output()
        usage = await self._usage_totals()
        data = {
            "id": self.run.message_id,
            **({"notification_id": f"dsh:{self.run.harness_session_id}:{self.target_turn}"}
               if self.metadata.get("dsh_native") is True and self.target_turn is not None else {}),
            "content": serialize_output(output),
            "output": output,
            "usage": usage,
            "done": done,
            **({"finish_reason": finish_reason or self.turn_reason.get("kind", "completed")} if done else {}),
            **(
                {"tool_calls": self._response_tool_calls()}
                if self._response_tool_calls()
                else {}
            ),
        }
        if self.event_emitter:
            await self.event_emitter({"type": "chat:completion", "data": data})
        await self._record_response_events(
            output=output,
            usage=usage,
            done=done,
            force=force,
            finish_reason=finish_reason,
        )
        await self._persist(force=force or done, done=done, output=output, usage=usage)

    async def _persist(
        self,
        *,
        force: bool,
        done: bool,
        output: Optional[list[dict]] = None,
        usage: Optional[dict] = None,
    ) -> None:
        now = time.monotonic()
        if not force and now - self.last_persist < _PERSIST_INTERVAL_SECONDS:
            return
        self.last_persist = now
        # Native DSH owns the durable transcript, cache, compaction and usage
        # history.  WangH still checkpoints the management projection below,
        # but must never mirror streaming output into OpenWebUI's legacy
        # ``chat.history`` JSON; doing so creates a second source of truth and
        # makes DSH resume/branch state diverge from the sidebar projection.
        if self.metadata.get("dsh_native") is True:
            await self._checkpoint_context()
            return
        if not is_saved_chat_id(self.run.chat_id):
            return
        output = output if output is not None else self.output()
        usage = usage if usage is not None else await self._usage_totals()
        message_state = {
            "parentId": self.metadata.get("parent_message_id"),
            "model": self.run.model_id,
            "content": serialize_output(output),
            "output": output,
            "usage": usage,
            "done": done,
        }
        if done and self.target_turn_end_seq is not None:
            message_state["harness"] = {
                "session_id": self.run.harness_session_id,
                "turn_end_seq": self.target_turn_end_seq,
            }
        await asyncio.to_thread(
            Chats.upsert_message_to_chat_by_id_and_message_id,
            self.run.chat_id,
            self.run.message_id,
            message_state,
        )
        if not done:
            await self._checkpoint_context()

    async def _checkpoint_context(self) -> None:
        if "dsh_edit_before_seq" in self.metadata and not self.prompt_admitted:
            return
        for _ in range(5):
            session = await asyncio.to_thread(Agents.get_session, self.run.session_id)
            if session is None:
                return
            state = copy.deepcopy(session.context_state or {})
            harness = _as_dict(state.get("harness")).copy()
            harness.pop("relay_expires_at", None)
            harness.update(
                {
                    "session_id": self.run.harness_session_id,
                    "last_seq": self.last_dsh_seq,
                    **(
                        {"turn_end_seq": self.target_turn_end_seq}
                        if self.target_turn_end_seq is not None
                        else {}
                    ),
                    "model": self.run.model_id,
                    "terminal_id": self.connection.get("id"),
                    "prompt_rpc_id": self.prompt_rpc_id,
                    "run_id": self.run.id,
                    "provider": self.provider,
                    "credential_ref": self.credential_ref,
                    "runtime_epoch": self.harness_epoch,
                    "projection_baseline": copy.deepcopy(self.projection_baseline),
                    "projection_baseline_session_id": self.run.harness_session_id,
                    "projections": copy.deepcopy(self.projections),
                    "projection_seqs": copy.deepcopy(self.projection_seqs),
                    **(
                        {"subagents": copy.deepcopy(self.subagents)}
                        if self.subagents
                        else {}
                    ),
                    "compaction": copy.deepcopy(self.compaction),
                    "interactions": copy.deepcopy(self.interactions),
                }
            )
            if getattr(self, "_session_ready", False):
                harness.update(
                    {
                        "session_ready_epoch": self._session_ready_epoch
                        or self.harness_epoch,
                        "session_ready_id": self.run.harness_session_id,
                        "session_ready_preset": self._session_ready_preset,
                    }
                )
            else:
                for key in (
                    "session_ready_epoch",
                    "session_ready_id",
                    "session_ready_preset",
                ):
                    harness.pop(key, None)
            state["harness"] = harness
            updated = await asyncio.to_thread(
                Agents.update_context,
                self.run.session_id,
                state=state,
                source_seq=max(session.context_source_seq, self.last_local_seq),
                expected_version=session.context_version,
            )
            if updated is not None:
                return

    async def _session_event(self, event: dict) -> None:
        try:
            seq = int(event.get("seq"))
        except (TypeError, ValueError):
            return
        if seq in self.seen_dsh_seqs:
            return
        self.seen_dsh_seqs.add(seq)
        self.last_dsh_seq = max(self.last_dsh_seq, seq)
        # Events are projected serially. Only this event's envelope is needed
        # by _append_event; retaining all payloads duplicates the entire stream
        # (including text and tool results) for the lifetime of a run.
        self.dsh_event_provenance = {
            f"harness:event:{seq}": {
                key: copy.deepcopy(event[key])
                for key in ("seq", "time", "sourceEventSeqs", "surfaceOp", "ignorable")
                if key in event
            }
        }

        event_type = str(event.get("type") or "")
        data = _as_dict(event.get("data"))
        event_time = float(event.get("time") or time.time() * 1000)

        event_rpc_id = _source_rpc_id(data) if event_type == "user/message" else None
        if event_type == "user/message" and event_rpc_id == self.prompt_rpc_id:
            self._native_prompt_seen = True
        owned_prompt = event_type == "user/message" and (
            event_rpc_id == self.prompt_rpc_id
            or event_rpc_id in self._queued_prompt_rpc_ids
        )
        if event_type == "turn/start":
            self.latest_turn = _positive_int(data.get("turn"))
            if (
                (
                    self._followup_turn_pending
                    or getattr(self, "_late_prompt_grace_deadline", None) is not None
                )
                and not self._replaying_history
                and self.target_turn is not None
                and self.latest_turn > self.target_turn
            ):
                self.target_turn = self.latest_turn
                self.target_turn_end_seq = None
                self.turn_reason = {}
                self.turn_finished = False
                self._followup_turn_pending = False
                self._late_prompt_grace_deadline = None
        elif owned_prompt:
            if getattr(self, "_late_prompt_grace_deadline", None) is not None:
                self._followup_turn_pending = True
                self.turn_finished = False
                self._late_prompt_grace_deadline = None
            self.target_turn = self.latest_turn
            self.prompt_admitted = True
            if event_rpc_id:
                self._queued_prompt_rpc_ids.discard(event_rpc_id)
            # DSH records the first step before admitting its user message.
            # Only that message identifies the request's owning turn.
            boundaries = getattr(self, "_pending_turn_boundaries", {})
            self._pending_turn_boundaries = {}
            prompt_provenance = self.dsh_event_provenance
            try:
                for boundary in boundaries.values():
                    if _as_dict(boundary.get("data")).get("turn") == self.target_turn:
                        self.seen_dsh_seqs.discard(int(boundary["seq"]))
                        await self._session_event(boundary)
            finally:
                self.dsh_event_provenance = prompt_provenance

        turn = _positive_int(data.get("turn")) if data.get("turn") is not None else None
        if owned_prompt:
            turn = self.target_turn
        step_number = (
            _positive_int(data.get("step")) if data.get("step") is not None else None
        )
        in_target = self.target_turn is not None and turn == self.target_turn

        if event_type == "session/title":
            await self._append_event(
                "session.title",
                data,
                dedupe_key=f"harness:event:{seq}",
                ignorable=True,
            )
        elif event_type.startswith("compaction/"):
            compaction_id = str(data.get("compactionId") or "")
            if event_type == "compaction/start":
                map_compaction = in_target or not self._replaying_history
                if map_compaction and compaction_id:
                    self._target_compaction_ids.add(compaction_id)
            elif event_type in {"compaction/summary", "compaction/end"}:
                map_compaction = (
                    compaction_id in self._target_compaction_ids
                    or not self._replaying_history
                )
            else:
                map_compaction = in_target or not self._replaying_history

            if map_compaction:
                self.compaction[event_type.split("/", 1)[1]] = {
                    "seq": seq,
                    "time": event_time,
                    **copy.deepcopy(data),
                }
                mapped = {
                    "compaction/start": "context.compaction.started",
                    "compaction/summary": "context.compaction.summary",
                    "compaction/prune": "context.compaction.pruned",
                    "compaction/end": (
                        "context.compaction.failed"
                        if data.get("error")
                        else "context.compaction.completed"
                    ),
                }.get(event_type, "context.compaction.event")
                await self._append_event(
                    mapped,
                    data,
                    turn=turn,
                    step=step_number,
                    dedupe_key=f"harness:event:{seq}",
                    ignorable=event_type in {"compaction/summary", "compaction/prune"},
                )
                if event_type == "compaction/end" and compaction_id:
                    self._target_compaction_ids.discard(compaction_id)
        elif (
            event_type in {"command/run", "command/done"}
            and not self._replaying_history
        ):
            failed = event_type == "command/done" and data.get("kind") == "error"
            await self._append_event(
                (
                    "command.failed"
                    if failed
                    else (
                        "command.completed"
                        if event_type == "command/done"
                        else "command.started"
                    )
                ),
                data,
                turn=turn,
                dedupe_key=f"harness:event:{seq}",
                ignorable=event_type == "command/done" and not failed,
            )

        if not in_target:
            if event_type == "turn/start":
                self._pending_turn_boundaries = {event_type: copy.deepcopy(event)}
            elif event_type == "step/start" and turn == self.latest_turn:
                self._pending_turn_boundaries[event_type] = copy.deepcopy(event)
            return

        if event_type == "turn/start":
            await self._append_event(
                "turn.started",
                data,
                turn=turn,
                dedupe_key=f"harness:event:{seq}",
            )
        elif event_type == "user/message":
            await self._append_event(
                "prompt.accepted",
                {
                    "rpc_id": event_rpc_id or self.prompt_rpc_id,
                    "workspace_files": list(self.prompt.files),
                },
                turn=turn,
                dedupe_key=f"harness:event:{seq}",
            )
        elif event_type == "step/start" and step_number is not None:
            step = self._step(turn, step_number)
            step.started_ms = event_time
            await self._append_event(
                "provider.started",
                {"provider_call_id": f"harness:{turn}:{step_number}"},
                turn=turn,
                step=step_number,
                dedupe_key=f"harness:event:{seq}",
            )
        elif event_type == "assistant/chunk" and step_number is not None:
            step = self._step(turn, step_number)
            chunk = _as_dict(data.get("chunk"))
            chunk_type = chunk.get("type")
            index = _positive_int(chunk.get("index"))
            if step.first_token_ms is None and _stream_chunk_has_token(chunk):
                step.first_token_ms = event_time
            if chunk_type == "block-start":
                step.blocks[index] = {"type": chunk.get("blockType"), "text": ""}
            elif chunk_type in {"text-delta", "reasoning-delta"}:
                block_type = "text" if chunk_type == "text-delta" else "reasoning"
                existing = step.blocks.get(index)
                if not isinstance(existing, dict) or existing.get("type") != block_type:
                    existing = {"type": block_type, "text": ""}
                existing["text"] = str(existing.get("text") or "") + str(
                    chunk.get("text") or ""
                )
                step.blocks[index] = existing
                await self._emit()
            elif chunk_type == "block-end" and isinstance(chunk.get("block"), dict):
                step.blocks[index] = copy.deepcopy(chunk["block"])
            elif chunk_type == "usage":
                step.usage = normalize_harness_usage(chunk.get("usage"))
                await self._append_event(
                    "provider.usage",
                    {"usage": copy.deepcopy(step.usage)},
                    turn=turn,
                    step=step_number,
                    dedupe_key=f"harness:event:{seq}",
                    ignorable=True,
                )
        elif (
            event_type == "assistant/message"
            and step_number is not None
            and event.get("surfaceOp", "append") == "append"
        ):
            step = self._step(turn, step_number)
            self._embedded_stream_stats(step, data.get("stream"))
            step.completed_ms = event_time
            message = _as_dict(data.get("message"))
            blocks = [
                block
                for block in _as_list(message.get("content"))
                if isinstance(block, dict)
            ]
            finalized = self._blocks_output(turn, step_number, blocks, complete=True)
            response_id = _provider_response_id(message)
            for item in finalized:
                if response_id and item.get("type") in {"message", "function_call"}:
                    item["provider_response_id"] = response_id
            self.committed_output.extend(finalized)
            usage = await self._record_usage(event, turn, step_number, message)
            await self._append_event(
                "assistant.completed",
                {
                    "message_id": message.get("id"),
                    "blocks": copy.deepcopy(blocks),
                    "usage": usage,
                    **({"provider_response_id": response_id} if response_id else {}),
                },
                turn=turn,
                step=step_number,
                dedupe_key=f"harness:event:{seq}",
                surface_op="append",
            )
            await self._emit(force=True)
        elif event_type == "assistant/attempt" and step_number is not None:
            step = self._step(turn, step_number)
            self._embedded_stream_stats(step, data.get("stream"))
            usage = await self._record_usage(event, turn, step_number, {})
            await self._append_event("provider.attempt.completed", {"usage": usage},
                turn=turn, step=step_number, dedupe_key=f"harness:event:{seq}", ignorable=True)
        elif event_type == "tool/call" and step_number is not None:
            call_id = str(data.get("callId") or _stable_id("call", self.run.id, seq))
            name = str(data.get("name") or "")
            arguments = data.get("arguments")
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments or {}, ensure_ascii=False)
            item = {
                "type": "function_call",
                "id": call_id,
                "call_id": call_id,
                "name": name,
                "arguments": arguments,
                "status": "in_progress",
            }
            self.committed_output.append(item)
            if name not in getattr(self, "caller_tool_names", set()):
                job = await asyncio.to_thread(
                    Agents.start_job,
                    run_id=self.run.id,
                    user_id=self.user.id,
                    kind="tool",
                    label=name or "Harness tool",
                    idempotency_key=f"tool:{turn}:{step_number}:{call_id}",
                    turn=turn,
                    step=step_number,
                    request={"call_id": call_id, "name": name, "arguments": arguments},
                    resource_limits=workspace_limits(),
                    **self.lease_kwargs,
                )
                self.job_ids[call_id] = job.id
            await self._append_event(
                "tool.called",
                {"call_id": call_id, "name": name, "arguments": arguments},
                turn=turn,
                step=step_number,
                dedupe_key=f"harness:event:{seq}",
                surface_op="append",
            )
            await self._emit(force=True)
        elif event_type == "tool/result" and step_number is not None:
            message = _as_dict(data.get("message"))
            source = _as_dict(message.get("source"))
            call_id = str(message.get("toolCallId") or source.get("callId") or "")
            result_blocks: list[dict] = [block for block in _as_list(message.get("content"))
                if isinstance(block, dict)] if message.get("role") == "tool" else []
            for block in _as_list(message.get("content")):
                block = _as_dict(block)
                if block.get("type") == "tool-result":
                    if not call_id:
                        call_id = str(block.get("toolCallId") or "")
                    result_blocks.extend(
                        item
                        for item in _as_list(block.get("content"))
                        if isinstance(item, dict)
                    )
            result_text = "".join(
                str(block.get("text") or "")
                for block in result_blocks
                if block.get("type") in {"text", "output_text", "input_text"}
            )
            error = _as_dict(data.get("error"))
            caller_owned = any(
                item.get("type") == "function_call"
                and item.get("call_id") == call_id
                and item.get("name") in getattr(self, "caller_tool_names", set())
                for item in getattr(self, "committed_output", [])
            )
            if not caller_owned:
                self.committed_output.append(
                    {
                        "type": "function_call_output",
                        "id": _stable_id("fco", self.run.id, call_id, seq),
                        "call_id": call_id,
                        "output": [{"type": "input_text", "text": result_text}],
                        "status": "completed",
                        **({"error": error} if error else {}),
                    }
                )
            for item in reversed(self.committed_output):
                if (
                    item.get("type") == "function_call"
                    and item.get("call_id") == call_id
                ):
                    item["status"] = "completed"
                    break
            job_id = self.job_ids.get(call_id)
            if job_id:
                await asyncio.to_thread(
                    Agents.finish_job,
                    job_id,
                    "failed" if error else "completed",
                    result={"output": result_text, "meta": data.get("meta")},
                    error=error or None,
                    **self.lease_kwargs,
                )
            await self._append_event(
                "tool.completed",
                {
                    "call_id": call_id,
                    "result": result_text,
                    "meta": data.get("meta"),
                    **({"error": error} if error else {}),
                },
                turn=turn,
                step=step_number,
                dedupe_key=f"harness:event:{seq}",
                surface_op="append",
            )
            await self._emit(force=True)
        elif event_type == "step/end" and step_number is not None:
            step = self._step(turn, step_number)
            step.completed_ms = step.completed_ms or event_time
            await self._append_event(
                "step.completed",
                data,
                turn=turn,
                step=step_number,
                dedupe_key=f"harness:event:{seq}",
                ignorable=True,
            )
        elif event_type == "turn/end":
            self.turn_reason = _as_dict(data.get("reason"))
            metadata = getattr(self, "metadata", None)
            if isinstance(metadata, dict) and not self._replaying_history:
                # The run ends when DSH closes the turn, not after the grace below.
                metadata["agent_finished_at"] = int(event_time)
            normal_end = self.turn_reason.get("kind") in {"completed", "max-tokens"}
            self._followup_turn_pending = (
                normal_end
                and any(item.get("placement") == "queued" for item in self.queue_items)
            )
            self.turn_finished = not self._followup_turn_pending
            self._late_prompt_grace_deadline = (
                time.monotonic() + _LATE_PROMPT_GRACE_SECONDS
                if normal_end
                and not self._followup_turn_pending
                and not self._replaying_history
                else None
            )
            self.target_turn_end_seq = seq
            await self._append_event(
                "turn.completed",
                data,
                turn=turn,
                dedupe_key=f"harness:event:{seq}",
            )

    async def _sync_jobs(self, jobs: list[dict]) -> None:
        snapshot = {
            str(job.get("id")): copy.deepcopy(job)
            for job in jobs
            if isinstance(job.get("id"), str) and job.get("id")
        }
        previous = self.dsh_jobs
        self.dsh_jobs = snapshot
        terminal_origin_run_ids: set[str] = set()
        persisted_active_jobs = []

        if not self._jobs_snapshot_seen:
            persisted_active_jobs = await asyncio.to_thread(
                Agents.list_active_provider_jobs,
                self.user.id,
                session_id=self.run.session_id,
            )
            for local in persisted_active_jobs:
                if local.provider_job_id:
                    self.dsh_job_ids[local.provider_job_id] = local.id
            self._jobs_snapshot_seen = True

        for dsh_id, job in snapshot.items():
            local = await asyncio.to_thread(
                Agents.start_job,
                run_id=self.run.id,
                user_id=self.user.id,
                kind=str(job.get("kind") or "harness"),
                label=str(job.get("label") or "Harness background job"),
                idempotency_key=f"dsh-job:{self.run.harness_session_id}:{dsh_id}",
                provider_job_id=dsh_id,
                turn=self.target_turn,
                request={"dsh_job": copy.deepcopy(job)},
                resource_limits=workspace_limits(),
                **self.lease_kwargs,
            )
            self.dsh_job_ids[dsh_id] = local.id
            status = str(job.get("status") or "running")
            if status in {"completed", "killed", "failed"}:
                mapped_status = {
                    "completed": "completed",
                    "killed": "cancelled",
                    "failed": "failed",
                }[status]
                finished = await asyncio.to_thread(
                    Agents.finish_job,
                    local.id,
                    mapped_status,
                    acting_run_id=self.run.id,
                    result={"dsh_job": copy.deepcopy(job)},
                    error=(
                        {"message": str(job.get("detail") or "Harness job failed")}
                        if status == "failed"
                        else None
                    ),
                    **self.lease_kwargs,
                )
                if finished is not None:
                    terminal_origin_run_ids.add(finished.run_id)

        disappeared_dsh_ids = {
            dsh_id
            for dsh_id, job in previous.items()
            if dsh_id not in snapshot and job.get("status") in {"running", "stopping"}
        }
        disappeared_dsh_ids.update(
            local.provider_job_id
            for local in persisted_active_jobs
            if local.provider_job_id and local.provider_job_id not in snapshot
        )
        for dsh_id in disappeared_dsh_ids:
            local_id = self.dsh_job_ids.get(dsh_id)
            if local_id:
                finished = await asyncio.to_thread(
                    Agents.finish_job,
                    local_id,
                    "interrupted",
                    acting_run_id=self.run.id,
                    error={
                        "message": "Harness background job left the active snapshot"
                    },
                    **self.lease_kwargs,
                )
                if finished is not None:
                    terminal_origin_run_ids.add(finished.run_id)

        for origin_run_id in terminal_origin_run_ids:
            try:
                await self._cleanup_finished_job_credentials(origin_run_id)
            except Exception as error:
                log.warning(
                    "Wanglab Harness could not clean credentials for finished job run %s: %s",
                    origin_run_id,
                    error,
                )

        digest = hashlib.sha256(
            json.dumps(
                list(snapshot.values()),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:24]
        await self._append_event(
            "jobs.snapshot",
            {"jobs": list(snapshot.values())},
            turn=self.target_turn,
            dedupe_key=f"harness:jobs:{digest}",
            ignorable=True,
        )

    async def _subagent_catalog_entry(
        self,
        entry: dict,
        *,
        previous: Optional[dict] = None,
        semaphore: Optional[asyncio.Semaphore] = None,
    ) -> dict:
        row = copy.deepcopy(entry)
        if row.get("kind") != "child":
            return row
        child_id = row.get("id")
        mode = row.get("mode")
        if not isinstance(child_id, str) or mode not in {"one-shot", "continuable"}:
            return row
        if (
            row.get("activity") != "running"
            and isinstance(previous, dict)
            and isinstance(previous.get("projections"), dict)
        ):
            row["projections"] = copy.deepcopy(previous["projections"])
            if previous.get("projections_as_of_seq") is not None:
                row["projections_as_of_seq"] = previous["projections_as_of_seq"]
            return row

        async def read_history() -> dict:
            return await asyncio.wait_for(
                self.client.rpc(
                    "subagent.history",
                    {
                        "parentSessionId": self.run.harness_session_id,
                        "childSessionId": child_id,
                        "mode": mode,
                        "maxMessages": 1,
                    },
                    rpc_id=(
                        f"agent-run:{self.run.id}:subagent-history:"
                        f"{hashlib.sha256(child_id.encode()).hexdigest()[:16]}:"
                        f"{time.time_ns()}"
                    ),
                    attempts=1,
                ),
                timeout=_SUBAGENT_HISTORY_TIMEOUT_SECONDS,
            )

        try:
            if semaphore is None:
                history = await read_history()
            else:
                async with semaphore:
                    history = await read_history()
        except (HarnessRuntimeError, asyncio.TimeoutError) as error:
            log.debug(
                "Wanglab Harness subagent %s projection read failed: %s",
                child_id,
                error,
            )
            return row

        projection_block = history.get("projections")
        if not isinstance(projection_block, dict):
            return row
        values = projection_block.get("values")
        if isinstance(values, dict):
            row["projections"] = copy.deepcopy(values)
        try:
            row["projections_as_of_seq"] = int(projection_block.get("asOfSeq"))
        except (TypeError, ValueError):
            pass
        return row

    async def _refresh_subagent_catalog(self) -> None:
        catalog = _as_dict(self.projections.get("subagentCatalog"))
        if not catalog:
            return

        entries = [
            copy.deepcopy(entry)
            for entry in _as_list(catalog.get("entries"))
            if isinstance(entry, dict)
        ]
        previous_entries = {
            str(entry.get("id")): entry
            for entry in _as_list(self.subagents.get("entries"))
            if isinstance(entry, dict) and entry.get("id") is not None
        }
        semaphore = asyncio.Semaphore(_SUBAGENT_HISTORY_CONCURRENCY)
        tasks = [
            asyncio.create_task(
                self._subagent_catalog_entry(
                    entry,
                    previous=previous_entries.get(str(entry.get("id"))),
                    semaphore=semaphore,
                )
            )
            for entry in entries
        ]
        done: set[asyncio.Task] = set()
        pending: set[asyncio.Task] = set()
        if tasks:
            done, pending = await asyncio.wait(
                tasks,
                timeout=_SUBAGENT_ENRICHMENT_BUDGET_SECONDS,
            )
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        enriched = []
        for entry, task in zip(entries, tasks):
            previous = previous_entries.get(str(entry.get("id")))
            fallback = copy.deepcopy(entry)
            if isinstance(previous, dict) and isinstance(
                previous.get("projections"), dict
            ):
                fallback["projections"] = copy.deepcopy(previous["projections"])
                if previous.get("projections_as_of_seq") is not None:
                    fallback["projections_as_of_seq"] = previous[
                        "projections_as_of_seq"
                    ]
            if task not in done or task.cancelled():
                enriched.append(fallback)
                continue
            try:
                enriched.append(task.result())
            except Exception as error:
                log.debug("Wanglab Harness subagent enrichment failed: %s", error)
                enriched.append(fallback)
        self.subagents = {
            "parent_session_id": self.run.harness_session_id,
            "parent_available": catalog.get("parentAvailable") is True,
            "entries": enriched,
            "refreshed_at": int(time.time() * 1000),
        }

    @staticmethod
    def _embedded_stream_stats(step: HarnessStep, records: Any) -> None:
        for record in _as_list(records):
            record = _as_dict(record)
            if record.get("type") in {"text-chunks", "reasoning-chunks", "tool-call-chunks"}:
                if step.first_token_ms is None:
                    timestamp = float(record.get("time0") or 0)
                    tool_call = record.get("type") == "tool-call-chunks"
                    if tool_call and record.get("name") is not None:
                        step.first_token_ms = timestamp
                        continue
                    deltas = _as_list(record.get("dt"))
                    fragments = _as_list(record.get("args" if tool_call else "texts"))
                    for index, text in enumerate(fragments):
                        if index:
                            timestamp += float(deltas[index - 1])
                        if text:
                            step.first_token_ms = timestamp
                            break
            elif record.get("type") == "chunk":
                chunk = _as_dict(record.get("chunk"))
                if step.first_token_ms is None and _stream_chunk_has_token(chunk):
                    step.first_token_ms = float(record.get("time") or 0)
                if chunk.get("type") == "usage":
                    step.usage = normalize_harness_usage(chunk.get("usage"))

    async def _assistant_stream(self, frame: dict) -> None:
        attempt_id = str(frame.get("attemptId") or "")
        if frame.get("type") == "start":
            self._active_attempts.clear()
            self._active_attempts[attempt_id] = {**frame, "nextIndex": 0}
            step = self._step(frame["turn"], frame["step"])
            step.blocks.clear()
            step.usage = None
            return
        active = self._active_attempts.get(attempt_id)
        if active is None:
            return
        if frame.get("type") == "end":
            self._active_attempts.pop(attempt_id, None)
            return
        if frame.get("type") != "chunk":
            return
        index = frame.get("index")
        if index != active["nextIndex"]:
            raise HarnessRuntimeError("DSH assistant stream lost its ordered chunk prefix")
        active["nextIndex"] += 1
        await self._assistant_chunk(active["turn"], active["step"], frame["time"], _as_dict(frame.get("chunk")))

    async def _assistant_chunk(self, turn: int, number: int, timestamp: float, chunk: dict) -> None:
        if turn != self.target_turn:
            return
        step = self._step(turn, number)
        kind = chunk.get("type")
        index = _positive_int(chunk.get("index"))
        if step.first_token_ms is None and _stream_chunk_has_token(chunk):
            step.first_token_ms = timestamp
        if kind == "block-start":
            step.blocks[index] = {"type": chunk.get("blockType"), "text": ""}
        elif kind in {"text-delta", "reasoning-delta"}:
            block_type = "text" if kind == "text-delta" else "reasoning"
            block = step.blocks.setdefault(index, {"type": block_type, "text": ""})
            block["text"] = str(block.get("text") or "") + str(chunk.get("text") or "")
            await self._emit()
        elif kind == "block-end" and isinstance(chunk.get("block"), dict):
            step.blocks[index] = copy.deepcopy(chunk["block"])
        elif kind == "usage":
            step.usage = normalize_harness_usage(chunk.get("usage"))

    def _projection(self, key: str, value: Any, seq: int) -> None:
        if seq < self.projection_seqs.get(key, -2):
            return
        self.projections[key] = copy.deepcopy(value)
        self.projection_seqs[key] = seq
        if key == "inbox":
            inbox = _as_dict(value)
            self.queue_items = [{"placement": placement, "message": message}
                for bucket, placement in (("next-turn", "queued"), ("next-step", "steer"))
                for message in _as_list(inbox.get(bucket)) if isinstance(message, dict)]
            self._queued_prompt_rpc_ids.update(rpc_id for item in self.queue_items
                if item["placement"] == "queued" for rpc_id in [_source_rpc_id(item["message"])] if rpc_id)
            if self._late_prompt_grace_deadline is not None and any(item["placement"] == "queued" for item in self.queue_items):
                self._followup_turn_pending = True
                self.turn_finished = False
                self._late_prompt_grace_deadline = None

    async def _frame(self, stream: str, frame: dict) -> None:
        kind = frame.get("type")
        if stream == "mux":
            if kind == "snapshot":
                events = [_as_dict(record.get("event")) for record in _as_list(frame.get("records"))
                    if isinstance(record, dict) and isinstance(record.get("event"), dict)]
                if self.target_turn is None:
                    self.target_turn = self._history_prompt_turn(events)
                for event in events:
                    await self._session_event(event)
                baseline = _as_dict(frame.get("projections"))
                for key, value in _as_dict(baseline.get("values")).items():
                    self._projection(key, value, int(baseline.get("asOfSeq", -1)))
                active = _as_dict(_as_dict(frame.get("assistantStream")).get("activeAttempt"))
                self._active_attempts.clear()
                if active:
                    self._active_attempts[active["attemptId"]] = dict(active)
                    step = self._step(active["turn"], active["step"])
                    step.blocks.clear()
                    self._embedded_stream_stats(step, active.get("stream"))
                    for record in _as_list(active.get("stream")):
                        record = _as_dict(record)
                        if record.get("type") in {"text-chunks", "reasoning-chunks"}:
                            await self._assistant_chunk(active["turn"], active["step"], record["time0"], {
                                "type": "text-delta" if record["type"] == "text-chunks" else "reasoning-delta",
                                "index": record["index"], "text": "".join(record["texts"])})
                        elif record.get("type") == "chunk":
                            await self._assistant_chunk(active["turn"], active["step"], record["time"], _as_dict(record.get("chunk")))
                self._subscribed.set()
            elif kind == "event":
                await self._session_event(_as_dict(frame.get("event")))
            elif kind == "assistant-stream":
                await self._assistant_stream(_as_dict(frame.get("frame")))
        elif stream == "control":
            if kind == "baseline":
                baseline = _as_dict(_as_dict(_as_dict(frame.get("value")).get("projections")).get(self.run.harness_session_id))
                for key, value in _as_dict(baseline.get("values")).items():
                    self._projection(key, value, int(baseline.get("asOfSeq", -1)))
            elif kind == "projection" and frame.get("sessionId") == self.run.harness_session_id:
                if "changes" in frame:
                    changes = frame["changes"]
                    if not isinstance(changes, list) or any(
                        not isinstance(change, dict)
                        or not isinstance(change.get("key"), str)
                        or "val" not in change
                        for change in changes
                    ):
                        raise HarnessRuntimeError("Wanglab Harness returned invalid projection changes")
                    # rc1 publishes one ordered batch at the committed event's seq.
                    # Watermarks remain per key, including keys sharing this seq.
                    seq = int(frame.get("seq", -1))
                    for change in changes:
                        self._projection(change["key"], change["val"], seq)
                else:
                    self._projection(frame["key"], frame.get("value"), int(frame.get("seq", -1)))
        elif stream == "jobs" and kind == "rows":
            await self._sync_jobs([job for job in _as_list(frame.get("jobs")) if isinstance(job, dict)])
            self._jobs_snapshot_ready.set()
        elif stream == "host":
            if kind == "ready":
                self._host_client_id = frame.get("clientId")
            elif kind == "emit" and frame.get("event") == "api-session/error":
                args = _as_list(frame.get("args"))
                if len(args) >= 2 and args[0] == self.run.harness_session_id:
                    raise HarnessRuntimeError(str(args[1]))
            elif kind == "waterfall":
                event_id = str(frame.get("eventId") or "")
                if frame.get("agentId") != self.run.harness_session_id or frame.get("event") not in {"approval/request", "user-questions/request"}:
                    await self.client.reply_event(self._host_client_id, event_id, {"kind": "next"})
                    return
                request = _as_dict(frame.get("request"))
                rpc_id = f"{self._host_client_id}:{event_id}"
                interaction_kind = "approval" if frame["event"] == "approval/request" else "question"
                self.interactions[event_id] = {"kind": interaction_kind, "status": "pending",
                    "rpc_id": rpc_id, **copy.deepcopy(request)}
                await self._append_event(f"interaction.{interaction_kind}.requested", {
                    "rpc_id": rpc_id, "correlation_id": event_id, **self.interactions[event_id]},
                    turn=self.target_turn, dedupe_key=f"harness:interaction:{event_id}:requested")
            elif kind == "cancel":
                interaction = self.interactions.get(str(frame.get("eventId")))
                if interaction is not None:
                    interaction["status"] = "resolved"
                    await self._append_event("interaction.resolved", {
                        "rpc_id": interaction["rpc_id"], "correlation_id": frame["eventId"],
                    }, turn=self.target_turn,
                        dedupe_key=f"harness:interaction:{frame['eventId']}:resolved")

    async def _pump(self, stream: str) -> None:
        try:
            async for frame in self.client.frames(stream):
                await self._stream_queue.put((stream, frame, None))
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            await self._stream_queue.put((stream, None, error))
        else:
            await self._stream_queue.put(
                (stream, None, HarnessRuntimeError(f"Harness {stream} stream closed"))
            )

    async def _start_streams(self) -> None:
        await self._stop_streams()
        await self.client.reset_streams()
        self._subscribed.clear()
        self._jobs_snapshot_ready.clear()
        self._stream_queue = asyncio.Queue()
        self.client.follow_address = {"kind": "session", "sessionId": self.run.harness_session_id}
        self._stream_tasks = [
            asyncio.create_task(self._pump("mux")),
            asyncio.create_task(self._pump("control")),
            asyncio.create_task(self._pump("host")),
            asyncio.create_task(self._pump("jobs")),
        ]

    async def _stop_streams(self) -> None:
        tasks, self._stream_tasks = self._stream_tasks, []
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError, Exception):
                await task

    async def _drain_until_subscribed(self) -> None:
        deadline = time.monotonic() + 10
        while not (self._subscribed.is_set() and self._jobs_snapshot_ready.is_set()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                stream, frame, error = await asyncio.wait_for(
                    self._stream_queue.get(), timeout=remaining
                )
            except TimeoutError:
                break
            if error:
                raise error
            await self._frame(stream, frame)
        if not (self._subscribed.is_set() and self._jobs_snapshot_ready.is_set()):
            missing = []
            if not self._subscribed.is_set():
                missing.append("session/follow snapshot")
            if not self._jobs_snapshot_ready.is_set():
                missing.append("job/list rows")
            raise HarnessRuntimeError(
                "Wanglab Harness subscription baseline timed out; missing "
                + ", ".join(missing)
            )

    async def _repair_history(self) -> None:
        events = await self._history()
        await self._initialize_projection_baseline(events)
        if self.target_turn is None:
            self.target_turn = self._history_prompt_turn(events)
        previous_replay_state = self._replaying_history
        self._replaying_history = True
        try:
            for event in events:
                await self._session_event(event)
        finally:
            self._replaying_history = previous_replay_state
        await self._checkpoint_context()

    async def _consume(self) -> None:
        reconnect_attempt = 0
        while True:
            if self.turn_finished:
                deadline = getattr(self, "_late_prompt_grace_deadline", None)
                if deadline is None:
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._late_prompt_grace_deadline = None
                    return
                try:
                    stream, frame, error = await asyncio.wait_for(
                        self._stream_queue.get(), timeout=remaining
                    )
                except asyncio.TimeoutError:
                    self._late_prompt_grace_deadline = None
                    return
            else:
                stream, frame, error = await self._stream_queue.get()
            if error is None:
                reconnect_attempt = 0
                await self._frame(stream, frame)
                continue

            await self._stop_streams()
            await self._repair_history()
            if (
                self.turn_finished
                and getattr(self, "_late_prompt_grace_deadline", None) is None
            ):
                return
            reconnect_attempt += 1
            await asyncio.sleep(min(5.0, 0.25 * 2 ** min(reconnect_attempt, 4)))
            await self._start_streams()
            await self._drain_until_subscribed()

    async def _bind_harness_session(self, session_id: str) -> None:
        if session_id == self.run.harness_session_id:
            return
        self._session_ready = False
        self._session_ready_epoch = ""
        self._session_ready_preset = ""
        self.run = await asyncio.to_thread(
            Agents.bind_harness_session,
            self.run.id,
            session_id,
            publish_session="dsh_edit_before_seq" not in self.metadata,
            **self.lease_kwargs,
        )
        # Cumulative values and their sequence watermarks belong to one native
        # log. A fork/replacement must establish its own pre-turn baseline.
        self.projection_baseline.clear()
        self.projections.clear()
        self.projection_seqs.clear()
        self.client.headers["X-Session-Id"] = self.run.harness_session_id

    async def _store_agent_preset(self, agent_preset: str) -> None:
        stored = await asyncio.to_thread(
            Agents.set_session_agent_preset,
            self.run.session_id,
            user_id=self.user.id,
            agent_preset=agent_preset,
        )
        if stored is None:
            raise HarnessRuntimeError(
                "WangH session disappeared while saving its DSH preset"
            )

    async def _create_or_select_harness_session(self) -> None:
        configured = _as_dict(self.run.config).get("agent_preset")
        agent_preset = configured.strip() if isinstance(configured, str) else ""
        if getattr(self, "_session_ready", False):
            return
        run_config = _as_dict(self.run.config)
        configured_cwd = run_config.get("native_cwd") or run_config.get("cwd")
        cwd = str(configured_cwd).strip() if configured_cwd else AGENT_WORKSPACE_ROOT
        payload = {"sessionId": self.run.harness_session_id, "cwd": cwd}
        if agent_preset:
            payload["agentPreset"] = agent_preset
        permission_preset = self.metadata.get("permission_preset")
        if permission_preset in ("read-only", "workspace-write", "danger-full-access"):
            payload["permissionPreset"] = permission_preset
        plan = _as_dict(run_config.get("harness_session"))
        allow_create = (
            str(plan.get("mode") or "new") == "new"
            or (plan.get("mode") == "continue" and self.metadata.get("dsh_unmaterialized_draft") is True)
        )
        try:
            ready = await ensure_dsh_session(
                self.client.rpc, payload, allow_create=allow_create,
                rpc_id=f"agent-run:{self.run.id}:session",
            )
        except DshSessionIdentityError as error:
            raise HarnessRuntimeError(str(error)) from error
        created = ready.value
        actual = created.get("agentPreset") if isinstance(created, dict) else created if isinstance(created, str) else None
        if agent_preset and actual != agent_preset:
            raise HarnessRuntimeError(
                "DSH did not commit the requested agent preset " f"{agent_preset!r}"
            )
        if isinstance(actual, str) and actual and ready.preset_recorded:
            await self._store_agent_preset(actual)
        # Unrecorded native presets follow the worker default. Rediscover that
        # default next time instead of pinning a transient value in WangH.
        self._session_ready = ready.preset_recorded
        self._session_ready_epoch = getattr(self, "harness_epoch", "")
        self._session_ready_preset = str(actual or agent_preset or "")

    async def _prepare_harness_session(self) -> None:
        plan = _as_dict(_as_dict(self.run.config).get("harness_session"))
        mode = str(plan.get("mode") or "new")
        if mode == "fork":
            source_session_id = plan.get("source_session_id")
            checkpoint_key = "before_seq" if "before_seq" in plan else "at_seq"
            checkpoint = plan.get(checkpoint_key)
            if not isinstance(source_session_id, str) or not source_session_id:
                raise HarnessRuntimeError("Harness fork source is unavailable")
            try:
                checkpoint = int(checkpoint)
            except (TypeError, ValueError) as error:
                raise HarnessRuntimeError(
                    "Harness fork checkpoint is invalid"
                ) from error
            # DSH 0.8 forks an inclusive atSeq prefix. The editor identifies
            # the user event to replace, so omit that event and its response.
            # Sending the former beforeSeq field silently selects the default
            # completed-turn boundary and retains the message being edited.
            if checkpoint_key == "before_seq":
                checkpoint -= 1
            if checkpoint < 0:
                raise HarnessRuntimeError("Harness fork checkpoint is invalid")
            forked = await self.client.rpc(
                "session.fork",
                {
                    "sessionId": source_session_id,
                    "atSeq": checkpoint,
                },
                rpc_id=f"agent-run:{self.run.id}:session-fork",
            )
            child_session_id = forked.get("sessionId")
            if not isinstance(child_session_id, str) or not child_session_id:
                raise HarnessRuntimeError("Harness fork returned no child session")
            await self._bind_harness_session(child_session_id)
        else:
            if mode not in {"new", "continue"}:
                raise HarnessRuntimeError(f"Unsupported Harness session mode: {mode}")
            planned_session_id = plan.get("session_id")
            if isinstance(planned_session_id, str) and planned_session_id:
                await self._bind_harness_session(planned_session_id)

        await self._create_or_select_harness_session()

    async def _native_prompt_payload(self, *, restore_files: bool = False) -> dict:
        """Restore retained file receipts only after the edited Session is forked."""
        payload = self.prompt.rpc_payload(self.run.harness_session_id, self.prompt_rpc_id)
        retained = _as_dict(self.metadata.get("dsh_retained_file_refs"))
        if restore_files and not retained:
            from open_webui.models.files import Files
            from open_webui.routers.dsh_web import _owned_native_prompt_files
            from open_webui.utils.dsh_file_attachments import retained_attachment_reference

            receipt_ids = {part["receiptId"] for part in payload["content"] if part["type"] == "file"}
            owned = await asyncio.to_thread(
                _owned_native_prompt_files, self.user, self.run.harness_session_id, receipt_ids,
            )
            if set(owned) != receipt_ids:
                raise HarnessRuntimeError("File receipt does not belong to this conversation")
            records = await asyncio.to_thread(Files.get_files_by_ids, [value[0] for value in owned.values()])
            records = {record.id: record for record in records}
            replacements = {}
            for receipt_id, (file_id, _, is_image) in owned.items():
                record = records.get(file_id)
                if record is None:
                    raise HarnessRuntimeError("The attachment is unavailable")
                ref = (_as_dict(record.meta.get("data")).get("native_image_ref")
                       if is_image else retained_attachment_reference(record))
                if not ref:
                    raise HarnessRuntimeError("The attachment is unavailable")
                replacements[receipt_id] = await self.client.stage_retained_file(
                    self.run.harness_session_id, record, ref,
                )
            payload["content"] = [
                replacements[part["receiptId"]] if part["type"] == "file" else part
                for part in payload["content"]
            ]
            return payload
        if not retained:
            return payload
        if "dsh_edit_before_seq" not in self.metadata:
            raise HarnessRuntimeError("Retained attachments require message editing")
        file_parts = [part for part in payload["content"] if part["type"] == "file"]
        if len(file_parts) != len(retained) or {part["receiptId"] for part in file_parts} != set(retained):
            raise HarnessRuntimeError("The edited attachment references are invalid")
        from open_webui.utils.dsh_file_attachments import lookup_owned_native_attachment_refs

        resolved = await asyncio.to_thread(
            lookup_owned_native_attachment_refs, str(self.user.id),
            [_as_dict(retained[part["receiptId"]]).get("attachment") for part in file_parts],
        )
        replacements = {}
        for part in file_parts:
            original = _as_dict(retained[part["receiptId"]])
            match = next(((record, ref) for record, ref in resolved
                          if record.id == original.get("file_id") and ref == original.get("attachment")), None)
            if match is None:
                raise HarnessRuntimeError("The edited attachment is unavailable")
            record, ref = match
            replacements[part["receiptId"]] = await self.client.stage_retained_file(
                self.run.harness_session_id, record, ref
            )
        payload["content"] = [
            replacements[part["receiptId"]] if part["type"] == "file" else part
            for part in payload["content"]
        ]
        return payload

    async def _restore_edit_capabilities(self) -> Optional[list[str]]:
        """Restore submit-time choices after fork setup and before prompt admission."""
        choices = self.metadata.get("dsh_edit_capabilities")
        if choices is None:
            return None
        if "dsh_edit_before_seq" not in self.metadata or not isinstance(choices, dict):
            raise HarnessRuntimeError("Edited capabilities require message editing")
        selected_tools = None
        for key, domain in (("enabledTools", "tools"), ("enabledSkills", "skills")):
            chosen = choices.get(key)
            if chosen is None:
                continue
            selected = await self.client.rpc(
                f"{domain[:-1]}.select",
                {"sessionId": self.run.harness_session_id, **chosen},
                rpc_id=f"agent-run:{self.run.id}:edit-{domain}",
            )
            if domain == "tools":
                selected_tools = selected["tools"]
        return selected_tools

    async def _execute_compaction(self, relay_token: str) -> dict:
        """Execute an idle command with this run's fresh, authorized model route."""
        await self._configure_provider(relay_token)
        events = await self._history()
        await self._initialize_projection_baseline(events)
        dispatch = await asyncio.to_thread(
            Agents.get_event_by_dedupe_key,
            self.run.id,
            "command:dispatch",
            user_id=self.user.id,
        )
        if dispatch is None:
            after_seq = max((int(event["seq"]) for event in events), default=-1)
            # A durable dispatch marker prevents a recovered worker from issuing
            # a second summary when the first RPC's outcome is uncertain.
            await self._append_event(
                "command.dispatched",
                {"after_seq": after_seq, "rpc_id": self.prompt_rpc_id},
                dedupe_key="command:dispatch",
            )
            execution = await self.client.rpc(
                "commands/execute",
                {
                    "args": {
                        "agentId": self.run.harness_session_id,
                        "line": "/compact",
                        "submittedAttachments": [],
                    }
                },
                rpc_id=self.prompt_rpc_id,
                attempts=1,
            )
            events = await self._history()
        else:
            after_seq = int(dispatch.data["after_seq"])
            started = next(
                (
                    event
                    for event in events
                    if int(event["seq"]) > after_seq
                    and event.get("type") == "command/run"
                    and event["data"].get("name") == "compact"
                ),
                None,
            )
            done = next(
                (
                    event["data"]
                    for event in events
                    if started is not None
                    and event.get("type") == "command/done"
                    and event["data"].get("commandId")
                    == started["data"]["commandId"]
                ),
                None,
            )
            if done is None:
                raise HarnessRuntimeError(
                    "Compaction was interrupted; inspect the conversation before retrying"
                )
            execution = {
                "commandId": done["commandId"],
                "result": {
                    key: done[key]
                    for key in ("kind", "text", "sourceEventSeq")
                    if key in done
                },
            }
        if not execution or "commandId" not in execution:
            raise HarnessRuntimeError("The Harness compaction command is unavailable")
        for event in events:
            if int(event["seq"]) > after_seq:
                await self._session_event(event)
        await self._checkpoint_context()
        await self._append_event(
            "command.result", execution, dedupe_key="command:result", ignorable=True
        )
        if execution["result"]["kind"] == "error":
            raise HarnessRuntimeError(execution["result"]["text"])
        return {
            "status": True,
            "agent_run_id": self.run.id,
            "session_id": self.run.harness_session_id,
            "usage": await self._usage_totals(),
        }

    async def execute(self, relay_token: str) -> dict:
        await self._synchronize_harness_epoch()
        await self._prepare_harness_session()
        self._refresh_provider_identity()
        try:
            if self.command is not None:
                return await self._execute_compaction(relay_token)
            # The provider profile and the event subscriptions are independent
            # setup paths. Starting both together removes one full gateway RTT
            # from the first-token path while bindModel still remains the
            # final operation inside _configure_provider.
            recovering = _positive_int(_as_dict(self.run.config).get("attempt_count")) > 1
            tool_definitions = None
            preserve_session_binding = False
            if recovering:
                # Replay needs the caller/server tool classification before
                # processing tool events, but must not reinstall native tools.
                if not is_image_model(self.model):
                    tool_definitions = await self._session_tool_definitions()
                await self._start_streams()
                await self._drain_until_subscribed()
                await self._repair_history()
                preserve_session_binding = (
                    self._harness_epoch_unchanged
                    and (self._native_prompt_seen or self._queue_has_prompt())
                )
                if preserve_session_binding:
                    self.prompt_admitted = True
                    await self._configure_provider(relay_token, preserve_session_binding=True)
                else:
                    await self._configure_provider(relay_token)
            else:
                await asyncio.gather(
                    self._configure_provider(relay_token),
                    self._start_streams(),
                )
                await self._drain_until_subscribed()
                await self._repair_history()

            # Register request-scoped function tools in DSH before admitting
            # the prompt.  The registration is idempotent per retry and keeps
            # all tool calls/results inside DSH's own agent loop.
            from open_webui.utils.professional_search import load_professional_search
            professional_config = await asyncio.to_thread(load_professional_search)
            professional_enabled = professional_config.enabled and bool(professional_config.key.get_secret_value())
            library_link = None
            if getattr(getattr(getattr(getattr(self, "request", None), "app", None), "state", None), "enable_library", False):
                from open_webui.utils.library.service import library_link as find_library_link
                library_link = await asyncio.to_thread(find_library_link, str(self.user.id), self.run.chat_id)
            # Paper Q&A answers from the user's Library; it never offers paid professional search.
            professional_enabled = professional_enabled and "paper_id" not in (library_link or {})
            from open_webui.utils.library.tools import surface_instructions
            instructions = surface_instructions(library_link)
            registered_tools = {} if preserve_session_binding else await self.client.rpc(
                "session.setTools",
                {
                    "sessionId": self.run.harness_session_id,
                    "tools": (
                        [] if is_image_model(self.model)
                        else tool_definitions if tool_definitions is not None
                        else await self._session_tool_definitions()
                    ),
                    **({
                        "imageExecutor": {
                            "token": internal_runtime_token(),
                            "runId": self.run.id,
                            "toolId": "builtin:generate_image",
                            "endpoint": f"{AGENT_HARNESS_PUBLIC_GATEWAY_URL.rstrip('/')}/internal/v1/tools/execute",
                        }
                    } if not is_image_model(self.model) and self.metadata.get("dsh_native") is True else {}),
                    **({"professionalSearchExecutor": {
                        "token": internal_runtime_token(), "runId": self.run.id,
                        "toolId": "builtin:web_research",
                        "endpoint": f"{AGENT_HARNESS_PUBLIC_GATEWAY_URL.rstrip('/')}/internal/v1/tools/execute",
                    }} if professional_enabled and not is_image_model(self.model)
                        and self.metadata.get("dsh_native") is True else {}),
                    **({"instructions": instructions} if instructions else {}),
                },
                rpc_id=f"agent-run:{self.run.id}:session-tools",
                attempts=3,
            )
            if not preserve_session_binding and "dsh_edit_before_seq" in self.metadata:
                edited_tools = await self._restore_edit_capabilities()
                if edited_tools is not None:
                    # setTools installs the image executor even when the fork's
                    # old tool selection hides it. Authorize the restored choice.
                    registered_tools["builtinTools"] = [name for name in edited_tools
                        if name in {"generate_image", "web_research"}
                        and (name != "web_research" or professional_enabled)
                        and not is_image_model(self.model) and self.metadata.get("dsh_native") is True]
            builtin_tools = [name for name in _as_list(_as_dict(registered_tools).get("builtinTools"))
                             if name in {"generate_image", "web_research"}]
            if not preserve_session_binding:
                from open_webui.routers.dsh_browser import BROWSER_TOOL_NAMES
                from open_webui.utils.library.tools import LIBRARY_TOOL_NAMES
                from open_webui.utils.library.writing_tools import WRITING_TOOL_NAMES

                builtin_tools.extend(name for name in (*sorted(BROWSER_TOOL_NAMES), *LIBRARY_TOOL_NAMES, *WRITING_TOOL_NAMES)
                                     if name in self.server_tool_names)
            if builtin_tools:
                await self._append_event(
                    "tool.executor.authorization",
                    {"session_id": self.run.harness_session_id, "tools": builtin_tools},
                    dedupe_key="tools:authorization", ignorable=True,
                )
                self.server_tool_names.update(builtin_tools)

            if not self.turn_finished:
                already_accepted = (
                    self.target_turn is not None or self._queue_has_prompt()
                )
                self.prompt_admitted = already_accepted
                if not already_accepted:
                    try:
                        await self.client.rpc(
                            "session.prompt",
                            await self._native_prompt_payload(),
                            rpc_id=self.prompt_rpc_id,
                            attempts=3,
                        )
                    except HarnessRpcError as error:
                        if (error.error.get("code") != "session/attachment-invalid"
                            or _as_dict(error.error.get("details")).get("reason") != "FILE_NOT_STAGED"):
                            raise
                        await self.client.rpc(
                            "session.prompt", await self._native_prompt_payload(restore_files=True),
                            rpc_id=self.prompt_rpc_id, attempts=3,
                        )
                    self.prompt_admitted = True
            if "dsh_edit_before_seq" in self.metadata:
                # Publish an edited history only after its replacement prompt is admitted.
                self.prompt_admitted = True
                self.run = await asyncio.to_thread(
                    Agents.bind_harness_session,
                    self.run.id,
                    self.run.harness_session_id,
                    **self.lease_kwargs,
                )
                await self._checkpoint_context()
            # Agent runs use milliseconds; OpenWebUI chat activity uses seconds.
            accepted_at = int(self.run.created_at) // 1000
            if self.metadata.get("dsh_native") is True:
                await asyncio.to_thread(
                    Chats.touch_chat_by_id_and_user_id,
                    self.run.chat_id,
                    self.user.id,
                    accepted_at,
                )
            await self._append_event(
                "prompt.admission",
                {"ok": True, "updated_at": accepted_at},
                dedupe_key="prompt:admission",
                ignorable=True,
            )
            if self.metadata.get("dsh_native") is True:
                emitter = get_event_emitter(self.metadata, update_db=False)
                if emitter:
                    with suppress(Exception):
                        await emitter({
                            "type": "chat:active",
                            "data": {"active": True, "updated_at": accepted_at},
                        })
                from open_webui.utils.user_memory.service import strip_for_title  # user-memory hook

                _schedule_openwebui_title_task(
                    self.request,
                    self.user,
                    run=self.run,
                    model_id=self.run.model_id,
                    messages=[{"role": "user", "content": strip_for_title(self.prompt.text)}],  # user-memory hook
                    event_emitter=get_event_emitter(self.metadata, update_db=False),
                )
            if not self.turn_finished:
                await self._consume()

            await self._checkpoint_context()
            reason = str(self.turn_reason.get("kind") or "completed")
            if reason == "error":
                error = _as_dict(self.turn_reason.get("error"))
                raise HarnessRuntimeError(
                    str(error.get("message") or "Wanglab Harness turn failed")
                )
            if reason in {"aborted", "interrupted"}:
                raise asyncio.CancelledError
            await self._emit(
                force=True,
                done=True,
                finish_reason=(
                    self._response_finish_reason() if reason == "completed" else reason
                ),
            )
            if self.metadata.get("dsh_native") is True and not is_image_model(self.model):
                from open_webui.utils.user_memory.service import schedule_turn_memory  # user-memory hook

                schedule_turn_memory(  # user-memory hook: background, never raises
                    self.request, self.user, run_id=self.run.id, chat_id=self.run.chat_id,
                    request_id=self.prompt_rpc_id, question=self.prompt.text, answer=self.response_content)
            if not is_image_model(self.model):
                try:
                    await self._refresh_subagent_catalog()
                    await self._checkpoint_context()
                except Exception as error:
                    log.warning(
                        "Wanglab Harness optional subagent catalog refresh failed: %s",
                        error,
                    )
            return {
                "status": True,
                "agent_run_id": self.run.id,
                "session_id": self.run.harness_session_id,
                "usage": await self._usage_totals(),
            }
        except HarnessRpcError as error:
            if not self.prompt_admitted:
                await self._append_event(
                    "prompt.admission",
                    {"ok": False, "error": error.error},
                    dedupe_key="prompt:admission",
                    ignorable=True,
                )
            raise
        except asyncio.CancelledError:
            with suppress(Exception):
                await self.client.rpc(
                    "session.cancel",
                    {"sessionId": self.run.harness_session_id},
                    rpc_id=f"agent-run:{self.run.id}:cancel",
                    attempts=1,
                )
            raise
        finally:
            try:
                await self.client.rpc(
                    "session.bindModel",
                    {
                        "sessionId": self.run.harness_session_id,
                        "owner": self.run.id,
                        "selection": None,
                    },
                    rpc_id=f"agent-run:{self.run.id}:release-model",
                    attempts=1,
                )
            except Exception:
                log.warning(
                    "Could not release Harness model binding for run %s",
                    self.run.id,
                    exc_info=True,
                )
            await self._stop_streams()
            if not self.defer_relay_cleanup:
                with suppress(Exception):
                    await asyncio.shield(self._cleanup_relay_credentials())


async def execute_harness_run(
    *,
    request: Request,
    run: AgentRunModel,
    user,
    model: dict,
    payload: dict,
    metadata: dict,
) -> dict:
    form_data = _as_dict(payload.get("form_data"))
    connection = connection_for_run(request, user, run)
    shared_worker = await _harness_worker_for_run(run)
    if shared_worker:
        base_url = shared_worker
        try:
            headers = harness_worker_headers()
        except HarnessPoolConfigurationError as error:
            raise HarnessRuntimeError(str(error)) from error
    else:
        direct_route = await ensure_agent_runtime(
            connection,
            user_id=user.id,
            context_id=_terminal_context_for_run(run),
        )
        if direct_route is not None:
            base_url, route_key = direct_route
            headers = _connection_headers(
                request, user, run, connection, authorization_key=route_key
            )
        else:
            base_url = agent_terminal_base_url(connection)
            headers = _connection_headers(request, user, run, connection)
    relay_token = getattr(getattr(request.state, "token", None), "credentials", None)
    if not relay_token:
        raise HarnessRuntimeError("Wanglab Harness relay identity is unavailable")
    emitter = get_event_emitter(metadata, update_db=False)
    if emitter:
        await emitter({"type": "chat:active", "data": {"active": True}})
    try:
        async with HarnessClient(base_url, headers) as client:
            executor = HarnessRunExecutor(
                request=request,
                run=run,
                user=user,
                model=model,
                form_data=form_data,
                metadata=metadata,
                client=client,
                connection=connection,
                defer_relay_cleanup=False,
            )
            result = await executor.execute(relay_token)
            return result
    except asyncio.CancelledError:
        if emitter:
            with suppress(Exception):
                await asyncio.shield(emitter({"type": "chat:tasks:cancel"}))
        raise
    except Exception as error:
        # DSH-native conversations surface errors through DSH events.  The
        # legacy message row is only a compatibility path for non-native API
        # callers and must not be written for the native iframe surface.
        if is_saved_chat_id(run.chat_id) and metadata.get("dsh_native") is not True:
            with suppress(Exception):
                await asyncio.to_thread(
                    Chats.upsert_message_to_chat_by_id_and_message_id,
                    run.chat_id,
                    run.message_id,
                    {
                        "parentId": metadata.get("parent_message_id"),
                        "model": run.model_id,
                        "error": {"content": str(error)},
                        "done": True,
                    },
                )
        if emitter:
            with suppress(Exception):
                await emitter(
                    {
                        "type": "chat:message:error",
                        "data": {"error": {"content": str(error)}},
                    }
                )
                await emitter({"type": "chat:tasks:cancel"})
        raise
    finally:
        if emitter:
            with suppress(Exception):
                await emitter({"type": "chat:active", "data": {"active": False}})


async def respond_harness_interaction(
    *, request: Request, user, run: AgentRunModel, rpc_id: str, value: dict
) -> dict:
    """Send a user-approved response to one pending Harness interaction."""
    if run.user_id != user.id:
        raise HarnessRuntimeError("Harness interaction was not found")
    client_id, separator, event_id = rpc_id.partition(":")
    if not separator or not client_id or not event_id or run.status not in {"leased", "running"}:
        raise HarnessRuntimeError("Harness interaction is no longer pending")
    requested = await asyncio.to_thread(Agents.get_event_by_dedupe_key,
        run.id, f"harness:interaction:{event_id}:requested", user_id=user.id)
    resolved = await asyncio.to_thread(Agents.get_event_by_dedupe_key,
        run.id, f"harness:interaction:{event_id}:resolved", user_id=user.id)
    if requested is None or resolved is not None or _as_dict(requested.data).get("rpc_id") != rpc_id:
        raise HarnessRuntimeError("Harness interaction does not belong to this run")
    kind = _as_dict(requested.data).get("kind")
    response_value = value
    if kind == "approval":
        response_value = value.get("outcome")
        if response_value not in {"allowed-once", "rejected", "cancelled"}:
            raise HarnessRuntimeError("Invalid Harness approval outcome")
    elif kind != "question":
        raise HarnessRuntimeError("Invalid Harness interaction kind")
    connection = connection_for_run(request, user, run)
    shared_worker = await _harness_worker_for_run(run)
    if shared_worker:
        base_url = shared_worker
        try:
            headers = harness_worker_headers()
        except HarnessPoolConfigurationError as error:
            raise HarnessRuntimeError(str(error)) from error
    else:
        direct_route = await ensure_agent_runtime(
            connection,
            user_id=user.id,
            context_id=_terminal_context_for_run(run),
        )
        if direct_route is not None:
            base_url, route_key = direct_route
            headers = _connection_headers(
                request, user, run, connection, authorization_key=route_key
            )
        else:
            base_url = agent_terminal_base_url(connection)
            headers = _connection_headers(request, user, run, connection)
    async with HarnessClient(base_url, headers) as client:
        return await client.respond(rpc_id, response_value)
