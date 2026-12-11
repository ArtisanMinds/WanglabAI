import asyncio
import hashlib
import json
import logging
import os
import re
import time
from contextlib import aclosing
from decimal import Decimal
from numbers import Number
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp
import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from open_webui.config import BYPASS_ADMIN_ACCESS_CONTROL
from open_webui.env import (
    AGENT_EVENT_PAGE_SIZE,
    AIOHTTP_CLIENT_READ_BUFFER_SIZE,
    AIOHTTP_CLIENT_SESSION_SSL,
    AIOHTTP_CLIENT_TIMEOUT,
    BYPASS_MODEL_ACCESS_CONTROL,
)
from open_webui.models.agents import ACTIVE_RUN_STATUSES, AgentRunNotFound, Agents
from open_webui.models.chats import ChatResponse, Chats
from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
from open_webui.models.files import Files
from open_webui.models.models import Models
from open_webui.models.projects import (
    ProjectForm,
    ProjectListResponse,
    ProjectModel,
    ProjectsTable,
    ProjectUpdateForm,
)
from open_webui.models.users import Users
from open_webui.utils.billing_settings import load_billing_settings
from open_webui.utils.web_tools import (
    WEB_TOOL_MODELS, WEB_TOOL_NAMES, billable_web_tool_response,
    resolve_web_tool_connection, resolve_web_tool_connection_ref,
    web_tool_capabilities, web_tool_request_snapshot,
)
from open_webui.utils.agent_runtime import (
    UnsupportedModelProtocol,
    cancel_agent_run,
    get_agent_runtime_status,
    is_image_model,
    load_agent_run_payload,
    normalize_dsh_protocol,
    protocol_for_model,
)
from open_webui.utils.auth import decode_token, get_verified_user
from open_webui.utils.harness_runtime import (
    HarnessRuntimeError,
    _catalog_model_id,
    authorized_subagent_child_models,
    canonical_usage_key,
    subagent_choice_efforts,
    user_subagent_preference,
    harness_provider_name,
    reconcile_finished_harness_jobs,
    respond_harness_interaction,
)
from open_webui.utils.new_api_billing import (
    NEW_API_BILLING_PENDING,
    NEW_API_REQUEST_ID_HEADER,
    lookup_new_api_billing_batch,
    merge_new_api_billing_record,
    new_api_endpoint_identity,
    new_api_billed_cost,
    resolve_new_api_usage,
)
from open_webui.utils.models import check_model_access, get_all_models
from open_webui.utils.provider_models import (
    build_connection_model_entries,
    connection_model_source,
    has_configured_connection_models,
    resolve_connection_model,
)
from open_webui.utils.credit.utils import ensure_sufficient_credit
from open_webui.utils.response import normalize_usage
from open_webui.routers.anthropic import (
    _build_anthropic_headers,
    _normalize_anthropic_api_base,
    _post_with_redirect,
)
from open_webui.routers.gemini import (
    _build_gemini_headers,
    _resolve_gemini_bases,
)
from open_webui.routers.openai import (
    get_headers_and_cookies,
    _normalize_openai_api_base_url,
    generate_chat_completion as generate_image_completion,
)
from open_webui.routers.response import (
    _normalize_responses_base_url,
)

router = APIRouter()
log = logging.getLogger(__name__)
Projects = ProjectsTable()

# Relay requests are the hot path for every WanglabAI runtime turn.  Keeping one connector
# per event loop removes a TCP (and, for HTTPS providers, TLS) handshake from
# every title/agent request while preserving the existing per-request auth and
# billing boundaries.  The session is transport-only; no response or usage
# state is shared between runs.
_relay_http_sessions: dict[int, aiohttp.ClientSession] = {}
_RELAY_HTTP_MAX_CONNECTIONS = 128
_RELAY_HTTP_MAX_KEEPALIVE = 64
_RELAY_HTTP_KEEPALIVE_SECONDS = 30.0


async def _get_relay_http_session() -> aiohttp.ClientSession:
    loop_id = id(asyncio.get_running_loop())
    session = _relay_http_sessions.get(loop_id)
    if session is not None and not session.closed:
        return session
    connector = aiohttp.TCPConnector(
        limit=_RELAY_HTTP_MAX_CONNECTIONS,
        limit_per_host=_RELAY_HTTP_MAX_KEEPALIVE,
        keepalive_timeout=_RELAY_HTTP_KEEPALIVE_SECONDS,
        enable_cleanup_closed=True,
    )
    session = aiohttp.ClientSession(
        connector=connector,
        cookie_jar=aiohttp.DummyCookieJar(),
        timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
        read_bufsize=AIOHTTP_CLIENT_READ_BUFFER_SIZE,
        trust_env=True,
    )
    _relay_http_sessions[loop_id] = session
    return session


async def close_relay_http_sessions() -> None:
    """Close pooled provider connections during WebUI shutdown and tests."""

    sessions = list(_relay_http_sessions.values())
    _relay_http_sessions.clear()
    for session in sessions:
        if not session.closed:
            await session.close()


_RELAY_GRACE_MS = 4 * 60 * 60 * 1000


def _env_nonnegative_float(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value >= 0 and value == value else default


def _env_nonnegative_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(0, value)


_RELAY_STREAM_DRAIN_SECONDS = min(
    5.0, _env_nonnegative_float("WANGLAB_RELAY_STREAM_DRAIN_SECONDS", 2.0)
)
_RELAY_RECONCILE_INTERVAL_SECONDS = max(
    65.0,
    _env_nonnegative_float("WANGLAB_NEW_API_BILLING_RECONCILE_INTERVAL", 65.0),
)
_RELAY_RECONCILE_BATCH_SIZE = min(
    1000,
    max(1, _env_nonnegative_int("WANGLAB_NEW_API_BILLING_RECONCILE_BATCH", 100)),
)
_RELAY_RECONCILE_MIN_AGE_MS = _env_nonnegative_int(
    "WANGLAB_NEW_API_BILLING_RECONCILE_MIN_AGE_MS", 1000
)
# New API commits its consume row shortly after a stream ends. While a pass
# leaves receipts unsettled, the next passes follow this short schedule.
_RELAY_RECONCILE_RETRY_SECONDS = (2.0, 5.0, 10.0, 30.0)
_RELAY_RECONCILE_LOCK = asyncio.Lock()
_RELAY_RECONCILE_WAKE_EVENTS: dict[asyncio.AbstractEventLoop, asyncio.Event] = {}
_RELAY_RECONCILE_WAKE_TIMERS: dict[asyncio.AbstractEventLoop, asyncio.TimerHandle] = {}
_RELAY_RECONCILE_LATEST_DUE: dict[asyncio.AbstractEventLoop, float] = {}
_RELAY_RECONCILE_CURSORS: dict[asyncio.AbstractEventLoop, tuple[int, str]] = {}
# Kept as an injection point for tests. The normal path shares one HTTP session
# across official token-log snapshots in a durable reconciliation batch.
_DEFAULT_RESOLVE_NEW_API_USAGE = resolve_new_api_usage
_HOP_BY_HOP_HEADERS = {
    "connection",
    "content-length",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


def _relay_request_purpose(request: Request) -> str | None:
    """Return DSH's purpose tag for one provider call, when present.

    The signed run identity remains the authorization boundary. This metadata
    only distinguishes auxiliary calls such as session-title from the target
    conversation turn for usage presentation.
    """

    value = request.headers.get("x-deepseek-harness-purpose")
    if not value:
        return None
    value = value.strip()
    return value[:64] or None


class HarnessInteractionResponseForm(BaseModel):
    value: dict = Field(default_factory=dict)


class _RelayUsageCapture:
    def __init__(self) -> None:
        self.buffer = ""
        self.data_lines: list[str] = []
        self.usage: dict[str, Any] = {}
        self.response_id: str | None = None
        self.terminal = False

    def _merge_usage(self, usage: dict) -> None:
        for key, value in usage.items():
            if isinstance(value, dict) and isinstance(self.usage.get(key), dict):
                self.usage[key] = {**self.usage[key], **value}
            else:
                self.usage[key] = value

    def _flush_event(self) -> None:
        if not self.data_lines:
            return
        payload = "\n".join(self.data_lines)
        self.data_lines.clear()
        if payload.strip() == "[DONE]":
            self.terminal = True
            return
        try:
            data = json.loads(payload)
        except (TypeError, ValueError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        response_id = data.get("provider_response_id") or data.get("id")
        if response_id not in {None, ""}:
            self.response_id = str(response_id)
        usage = data.get("usage")
        if isinstance(usage, dict):
            self._merge_usage(usage)

    def feed(self, chunk: bytes | str) -> None:
        self.buffer += (
            chunk.decode("utf-8", errors="replace")
            if isinstance(chunk, bytes)
            else str(chunk)
        )
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            line = line.rstrip("\r")
            if not line:
                self._flush_event()
            elif line.startswith("data:"):
                self.data_lines.append(line[5:].lstrip())

    def finish(self) -> None:
        if self.buffer:
            line = self.buffer.rstrip("\r")
            self.buffer = ""
            if line.startswith("data:"):
                self.data_lines.append(line[5:].lstrip())
        self._flush_event()


class _AnthropicUsageCapture:
    def __init__(self) -> None:
        self.buffer = ""
        self.data_lines: list[str] = []
        self.usage: dict[str, Any] = {}
        self.response_id: str | None = None
        self.terminal = False

    def _merge_usage(self, usage: Any) -> None:
        if not isinstance(usage, dict):
            return
        for key, value in usage.items():
            if value is not None:
                self.usage[key] = value

    def capture_payload(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("type") in {"message_stop", "error"}:
            self.terminal = True
        message = payload.get("message")
        if isinstance(message, dict):
            response_id = message.get("id")
            self._merge_usage(message.get("usage"))
        else:
            response_id = payload.get("id")
        if response_id not in {None, ""}:
            self.response_id = str(response_id)
        self._merge_usage(payload.get("usage"))

    def _flush_event(self) -> None:
        if not self.data_lines:
            return
        raw = "\n".join(self.data_lines)
        self.data_lines.clear()
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return
        self.capture_payload(payload)

    def feed(self, chunk: bytes | str) -> None:
        self.buffer += (
            chunk.decode("utf-8", errors="replace")
            if isinstance(chunk, bytes)
            else str(chunk)
        )
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            line = line.rstrip("\r")
            if not line:
                self._flush_event()
            elif line.startswith("data:"):
                self.data_lines.append(line[5:].lstrip())

    def finish(self) -> None:
        if self.buffer:
            line = self.buffer.rstrip("\r")
            self.buffer = ""
            if line.startswith("data:"):
                self.data_lines.append(line[5:].lstrip())
        self._flush_event()


class _AnthropicSearchCapture(_AnthropicUsageCapture):
    """Distinguish empty upstream tool input from argument loss after the relay."""

    def __init__(self, request_id: str | None):
        super().__init__()
        self.request_id = request_id if request_id and re.fullmatch(r"[\w.-]{1,128}", request_id) else None
        self.search_blocks: dict[int, str] = {}

    def capture_payload(self, payload: Any) -> None:
        super().capture_payload(payload)
        if not isinstance(payload, dict) or type(index := payload.get("index")) is not int:
            return
        kind = payload.get("type")
        if kind == "content_block_start":
            block = payload.get("content_block")
            if (isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "web_search"
                    and block.get("input") == {}):
                self.search_blocks[index] = ""
        elif index in self.search_blocks:
            if kind == "content_block_delta":
                delta = payload.get("delta")
                if not isinstance(delta, dict) or delta.get("type") != "input_json_delta":
                    return
                fragment = delta.get("partial_json")
                if isinstance(fragment, str):
                    fragment = fragment.strip(" \t\r\n")
                    if fragment in ("", "{", "}") or re.fullmatch(r"\{[ \t\r\n]*\}", fragment):
                        shape = self.search_blocks[index] + ("{}" if len(fragment) >= 2 else fragment)
                        if shape in ("", "{", "{}"):
                            self.search_blocks[index] = shape
                            return
                # A nonempty argument stream no longer needs tracking.
                del self.search_blocks[index]
            elif kind == "content_block_stop":
                shape = self.search_blocks.pop(index)
                if shape in ("", "{}"):
                    log.warning("Anthropic web_search received empty upstream input request_id=%s deltas=%s",
                                self.request_id, "empty_object" if shape else "no_arguments")


class _ResponsesUsageCapture(_AnthropicUsageCapture):
    def capture_payload(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("type") in {
            "response.completed", "response.incomplete", "response.failed", "error"
        }:
            self.terminal = True
        response = payload.get("response")
        if not isinstance(response, dict):
            response = payload
        response_id = response.get("id") or payload.get("response_id")
        if response_id not in {None, ""}:
            self.response_id = str(response_id)
        self._merge_usage(response.get("usage"))


class _GeminiUsageCapture(_AnthropicUsageCapture):
    """Capture native Gemini response metadata without changing its wire body."""

    def capture_payload(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        response_id = payload.get("responseId") or payload.get("response_id")
        if response_id not in {None, ""}:
            self.response_id = str(response_id)
        usage = payload.get("usageMetadata")
        if isinstance(usage, dict):
            # Keep the provider's camelCase names. ``normalize_usage`` maps
            # them to WangH's disjoint input/cache/output buckets while the
            # original object remains available for New API reconciliation.
            self._merge_usage(usage)
        self._merge_usage(payload.get("usage"))


def relay_run_eligible(run, *, now_ms: int | None = None) -> bool:
    if run.status in ACTIVE_RUN_STATUSES:
        return True
    if run.status != "completed" or run.finished_at is None:
        return False
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    run_finished_at = int(run.finished_at)
    if now_ms <= run_finished_at + _RELAY_GRACE_MS:
        return True
    has_active_jobs, last_job_finished_at = Agents.provider_job_relay_state(
        run.user_id,
        run_id=run.id,
    )
    if has_active_jobs:
        return True
    grace_started_at = max(run_finished_at, last_job_finished_at or 0)
    return now_ms <= grace_started_at + _RELAY_GRACE_MS


def _relay_headers(headers: Any) -> dict[str, str]:
    return {
        str(key): str(value)
        for key, value in headers.items()
        if str(key).lower() not in _HOP_BY_HOP_HEADERS
    }


def _header_value(headers: Any, name: str) -> str | None:
    """Read a response header without relying on a particular mapping type."""
    if headers is None:
        return None
    try:
        value = headers.get(name)
    except AttributeError:
        value = None
    if value not in {None, ""}:
        return str(value).strip() or None
    try:
        for key, candidate in headers.items():
            if str(key).lower() == name.lower():
                text = str(candidate).strip()
                return text or None
    except AttributeError:
        return None
    return None


def _relay_metadata(run, run_metadata: dict, user_id: str) -> dict:
    return {
        "user_id": user_id,
        "session_id": run_metadata.get("session_id") or run.chat_id,
        "chat_id": run.chat_id,
        "message_id": run.message_id,
        **({"image_generation": run_metadata["image_generation"]} if isinstance(run_metadata.get("image_generation"), dict) else {}),
    }


def _relay_claims(request: Request) -> dict:
    token = getattr(getattr(request.state, "token", None), "credentials", "")
    claims = decode_token(token) if token and not token.startswith("sk-") else None
    if not isinstance(claims, dict) or claims.get("harness_relay") is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Harness relay identity is required",
        )
    return claims


def _relay_run_identity(
    path_run_id: str | None,
    header_run_id: str | None,
) -> str | None:
    """Join the optional scoped path and legacy run header.

    DSH hosted-search calls carry the run in the relay URL, while older
    adapters use ``X-Wanglab-Agent-Run-Id``.  When both are present they are
    two representations of the same identity, never alternatives.  Reject a
    mismatch before the JWT/run admission check so a caller cannot select a
    different run by mixing transports.
    """

    path_value = str(path_run_id or "").strip() or None
    header_value = str(header_run_id or "").strip() or None
    if (
        path_value is not None
        and header_value is not None
        and path_value != header_value
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Harness relay path and header run identities do not match",
        )
    return path_value or header_value


def _relay_protocol(run) -> str:
    """Resolve a persisted run protocol or reject it fail-closed."""

    try:
        return normalize_dsh_protocol(run.protocol)
    except UnsupportedModelProtocol as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Harness run protocol is not supported by DSH",
        ) from error


def _normalize_relay_run_protocol(run):
    """Return a relay run with its durable protocol in DSH canonical form.

    Older AgentRun rows may contain OpenWebUI-era aliases such as ``gemini``
    or ``responses``.  Normalize those once before any protocol-specific
    relay branch runs.  An unknown nonblank value is an invalid persisted
    contract and must fail closed instead of falling through to the legacy
    Chat Completions adapter.
    """

    protocol = _relay_protocol(run)
    if protocol == run.protocol:
        return run
    return run.model_copy(update={"protocol": protocol})


def _relay_model_identity_values(model_id: str, model: dict) -> dict[str, set[str]]:
    """Collect the administrator id, catalog id, and configured aliases.

    The relay receives the id emitted by a DSH provider, while OpenWebUI may
    persist a different display id. Keep the buckets separate so exact model
    ids win over catalog aliases when more than one row happens to advertise
    the same provider model.
    """

    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
    openai = model.get("openai") if isinstance(model.get("openai"), dict) else {}

    def values(*candidates: object) -> set[str]:
        return {
            value.strip()
            for value in (
                str(item) if isinstance(item, str) else "" for item in candidates
            )
            if value.strip()
        }

    catalog = values(
        model.get("catalogModelId"),
        model.get("catalog_model_id"),
        model.get("base_model_id"),
        info.get("catalogModelId"),
        info.get("catalog_model_id"),
        info.get("base_model_id"),
        meta.get("catalogModelId"),
        meta.get("catalog_model_id"),
        meta.get("base_model_id"),
        openai.get("catalogModelId"),
        openai.get("catalog_model_id"),
    )
    administrator = values(
        model_id,
        model.get("id"),
        info.get("id"),
    )
    aliases = values(
        model.get("name"),
        model.get("display_name"),
        info.get("name"),
        info.get("display_name"),
        openai.get("id"),
        openai.get("name"),
    )
    return {
        "administrator": administrator,
        "catalog": catalog,
        "aliases": aliases,
    }


def _relay_api_config_for_index(
    request: Request, index: object
) -> tuple[str, str, dict]:
    """Return one enabled provider connection by its persisted index.

    OpenWebUI stores connection configuration under string keys in most
    deployments, but older installations used integer keys.  Keep that
    compatibility here so every native relay resolves the same URL, key and
    protocol instead of each route implementing a subtly different lookup.
    """

    try:
        connection_index = int(index)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Harness provider connection index is invalid",
        )
    config = getattr(getattr(request.app, "state", None), "config", None)
    urls = getattr(config, "OPENAI_API_BASE_URLS", ()) or ()
    keys = getattr(config, "OPENAI_API_KEYS", ()) or ()
    if connection_index < 0 or connection_index >= len(urls):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Harness provider connection index is unavailable",
        )
    url = str(urls[connection_index] or "").strip()
    if not url:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Harness provider connection URL is empty",
        )
    api_configs = getattr(config, "OPENAI_API_CONFIGS", {}) or {}
    api_config = {}
    if isinstance(api_configs, dict):
        api_config = (
            api_configs.get(str(connection_index))
            or api_configs.get(connection_index)
            or api_configs.get(url)
            or {}
        )
    if not isinstance(api_config, dict):
        api_config = {}
    if api_config.get("enable", True) is False:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Harness provider connection is disabled",
        )
    try:
        key = str(keys[connection_index] or "")
    except (IndexError, TypeError):
        key = ""
    return url, key, api_config


def _relay_connection_protocol(api_config: dict) -> str:
    """Normalize a persisted connection protocol without guessing unknown ones."""

    try:
        return normalize_dsh_protocol(api_config.get("api_type"))
    except UnsupportedModelProtocol:
        return ""


def _relay_model_entry_protocol(api_config: dict, entry: dict | None) -> str:
    """Resolve an explicit model-row protocol before the connection fallback."""

    if isinstance(entry, dict):
        for key in ("protocol", "api"):
            value = entry.get(key)
            if value not in (None, ""):
                try:
                    return normalize_dsh_protocol(value)
                except UnsupportedModelProtocol:
                    return ""
    return _relay_connection_protocol(api_config)


def _is_deepseek_catalog_model(model: dict, entry: dict | None = None) -> bool:
    """Return whether explicit model metadata selects DSH's DeepSeek adapter."""

    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
    openai = model.get("openai") if isinstance(model.get("openai"), dict) else {}
    values = []
    for source in (model, info, meta, openai, entry or {}):
        values.extend(
            (
                source.get("catalogProvider"),
                source.get("catalog_provider"),
                source.get("provider_family"),
            )
        )
    normalized = {
        str(value or "").strip().lower().replace("_", "-")
        for value in values
        if str(value or "").strip()
    }
    return bool(normalized.intersection({"deepseek", "deepseek-official"}))


def _configured_entry_for_identities(
    api_config: dict, identities: dict[str, set[str]]
) -> dict | None:
    """Match one configured connection model entry case-insensitively."""

    targets = set().union(*identities.values())
    folded = {value.casefold() for value in targets}
    for entry in build_connection_model_entries(api_config):
        candidates = {
            str(entry.get(key) or "").strip()
            for key in (
                "id",
                "display_name",
                "name",
                "model",
                "instant_model",
                "think_model",
            )
        }
        candidates.discard("")
        if targets.intersection(candidates) or folded.intersection(
            value.casefold() for value in candidates
        ):
            return entry
    return None


async def _resolve_native_relay_connection(
    request: Request,
    model_id: str,
    *,
    model: dict | None = None,
    expected_protocol: str,
    label: str,
) -> tuple[str, str, dict, str]:
    """Resolve an authorized model row to one native provider connection.

    ``OPENAI_MODELS`` is only a discovery cache and may omit administrator
    display aliases.  The durable model row and configured model record are
    therefore first-class sources.  A connection is accepted only when it is
    enabled and its configured protocol exactly matches the DSH run protocol.
    """

    if model is None:
        state_models = getattr(request.app.state, "MODELS", {}) or {}
        candidate = state_models.get(model_id) if hasattr(state_models, "get") else None
        model = candidate if isinstance(candidate, dict) else {"id": model_id}
    else:
        model = dict(model)

    identities = _relay_model_identity_values(model_id, model)
    identities["administrator"].add(str(model_id).strip())
    catalog_model_id = _relay_catalog_model_id(model, model_id)
    if catalog_model_id:
        identities["catalog"].add(catalog_model_id)

    config = getattr(getattr(request.app, "state", None), "config", None)
    api_configs = getattr(config, "OPENAI_API_CONFIGS", {}) or {}
    base_urls = getattr(config, "OPENAI_API_BASE_URLS", ()) or ()
    if not isinstance(api_configs, dict):
        api_configs = {}

    # Preserve the administrator annotation as the primary route.  Discovery
    # rows and configured aliases are fallbacks for legacy rows only.
    indices: list[int] = []
    raw_indices = []
    for source in (
        model,
        model.get("info") if isinstance(model.get("info"), dict) else {},
        model.get("openai") if isinstance(model.get("openai"), dict) else {},
    ):
        raw_indices.append(source.get("urlIdx"))
    provider_models = getattr(request.app.state, "OPENAI_MODELS", {}) or {}
    if isinstance(provider_models, dict):
        for identity in sorted(set().union(*identities.values())):
            row = provider_models.get(identity)
            if isinstance(row, dict):
                raw_indices.append(row.get("urlIdx"))
            for key, row in provider_models.items():
                if (
                    not isinstance(row, dict)
                    or str(key).casefold() != identity.casefold()
                ):
                    continue
                raw_indices.append(row.get("urlIdx"))
    for raw in raw_indices:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value not in indices:
            indices.append(value)

    # Scan configured connections so a display alias remains routable when
    # both the model row and provider discovery cache predate the alias.
    for raw_index, api_config in api_configs.items():
        if not isinstance(api_config, dict) or api_config.get("enable", True) is False:
            continue
        entry = _configured_entry_for_identities(api_config, identities)
        if entry is None:
            continue
        try:
            value = int(raw_index)
        except (TypeError, ValueError):
            continue
        if value not in indices:
            indices.append(value)

    wrong_protocol = False
    for index in indices:
        if index < 0 or index >= len(base_urls):
            continue
        try:
            url, key, api_config = _relay_api_config_for_index(request, index)
        except HTTPException as error:
            if error.status_code == status.HTTP_404_NOT_FOUND:
                continue
            raise
        entry = _configured_entry_for_identities(api_config, identities)
        connection_protocol = _relay_model_entry_protocol(api_config, entry)
        # New API exposes Chat Completions and Anthropic Messages on the same
        # base URL. Older administrator rows grouped DeepSeek and Claude in one
        # Messages-labelled connection. DSH's explicit DeepSeek catalog route
        # still owns the wire and posts /chat/completions on that same gateway.
        deepseek_chat_on_shared_gateway = (
            expected_protocol == "openai-completions"
            and connection_protocol == "anthropic-messages"
            and _is_deepseek_catalog_model(model, entry)
        )
        if (
            connection_protocol != expected_protocol
            and not deepseek_chat_on_shared_gateway
        ):
            wrong_protocol = True
            continue
        has_model_map = has_configured_connection_models(api_config)
        if has_model_map and entry is None:
            # A configured connection with an explicit model map must not be
            # used for an unrelated administrator row.
            continue
        upstream_model = str(
            (entry or {}).get("model")
            or catalog_model_id
            or model.get("base_model_id")
            or model_id
        ).strip()
        if not upstream_model:
            continue
        return url, key, api_config, upstream_model

    if wrong_protocol:
        if expected_protocol == "anthropic-messages":
            detail = "Harness Anthropic relay connection uses a non-Anthropic protocol"
        else:
            detail = f"Harness {label} relay connection protocol does not match the selected model"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        )
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Harness {label} relay connection was not found",
    )


async def _resolve_authorized_relay_model(
    request: Request, user, model_id: str
) -> tuple[str, dict]:
    """Resolve a relay model only from the administrator-managed catalog."""

    try:
        from open_webui.routers.dsh_web import _authorized_model_catalog
    except ImportError as error:  # pragma: no cover - packaging failure
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Harness model catalog is unavailable",
        ) from error

    catalog = _authorized_model_catalog(request, user)
    exact = catalog.get(model_id)
    if isinstance(exact, dict):
        return model_id, exact

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Harness relay model is not an authorized OpenWebUI model",
    )


async def _relay_run_and_model(
    request: Request,
    user,
    *,
    requested_model: Any,
    run_header: str | None,
):
    claims = _relay_claims(request)
    run_id = str(claims.get("agent_run_id") or "")
    if run_header != run_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Harness relay run identity does not match",
        )
    run = Agents.get_run(run_id, user_id=user.id)
    if run is None or not relay_run_eligible(run):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Harness Agent run is not relay-eligible",
        )
    # Every relay, including subagents, checks the balance before contacting
    # the provider. New API determines the charge after the response.
    ensure_sufficient_credit(
        str(user.id),
        request=request,
        metadata={
            "chat_id": getattr(run, "chat_id", None),
            "message_id": getattr(run, "message_id", None),
        },
    )
    run = _normalize_relay_run_protocol(run)
    relay_model_id = run.model_id
    payload = load_agent_run_payload(run.id)
    run_metadata = payload.get("metadata") or {}
    if run_metadata.get("direct"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Direct Connections are not supported by Wanglab Harness",
        )
    child_choice = None
    child_model_id = getattr(request, "headers", {}).get("x-wanglab-child-model-id")
    search_child_model_id = claims.get("search_child_model_id")
    if search_child_model_id is not None:
        if child_model_id is not None and child_model_id != search_child_model_id:
            raise HTTPException(status_code=403, detail="Harness child model identities do not match")
        child_model_id = search_child_model_id
    if child_model_id is not None:
        child_route = next(
            (
                (choice, model_id, model)
                for choice, model_id, model in authorized_subagent_child_models(request, user)
                if model_id == child_model_id
            ),
            None,
        )
        if child_route is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Harness child model is not authorized",
            )
        child_choice, relay_model_id, model = child_route
        run = run.model_copy(
            update={
                "model_id": relay_model_id,
                "protocol": protocol_for_model(model),
            }
        )
    else:
        relay_model_id, model = await _resolve_authorized_relay_model(
            request, user, str(relay_model_id)
        )
    allowed_model_ids = {relay_model_id, _relay_catalog_model_id(model, relay_model_id)}
    if child_choice is not None:
        allowed_model_ids.add(child_choice)
    if not isinstance(requested_model, str) or requested_model not in allowed_model_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Harness relay model does not match the Agent run",
        )
    if not BYPASS_MODEL_ACCESS_CONTROL and (
        user.role != "admin" or not BYPASS_ADMIN_ACCESS_CONTROL
    ):
        try:
            check_model_access(
                user,
                model,
                model_info=Models.get_model_by_id(relay_model_id),
            )
        except Exception as error:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Harness relay model was not found",
            ) from error
    request.state.metadata = _relay_metadata(run, run_metadata, user.id)
    return run, model, False


def _relay_total_price(cost: dict) -> Decimal | None:
    return new_api_billed_cost(cost)


def _is_authoritative_new_api_cost(cost: dict) -> bool:
    """Return whether ``cost`` can mutate a user's balance.

    Relay responses may contain provider estimates (and older rows may even
    contain local model prices).  Those values remain useful audit metadata,
    but New API's consume log is the only billing authority for WangH relay
    calls.  Require both the explicit source marker and the joined request id
    so a bare ``total_price`` can never reach the credit ledger.
    """

    if not isinstance(cost, dict):
        return False
    if cost.get("new_api_billing_source") != "new_api":
        return False
    if bool(cost.get(NEW_API_BILLING_PENDING)):
        return False
    request_id = str(cost.get("new_api_request_id") or "").strip()
    return bool(request_id)


def _settle_relay_credit(
    *,
    user,
    run,
    model_id: str,
    usage: dict,
    cost: dict,
    settlement_key: str,
    api_path: str,
    request_purpose: str | None = None,
    occurred_at: int | None = None,
) -> bool:
    """Persist one authoritative relay charge.

    Anthropic Messages and OpenAI Responses are proxied directly by WangH,
    bypassing OpenWebUI's regular ``CreditDeduct`` wrapper.  Their balance
    mutation therefore happens here and is protected by CreditLog's database
    idempotency constraint.
    """

    # Never charge from a provider/local estimate.  The receipt must have
    # already been joined with New API's token-consume log.
    if not _is_authoritative_new_api_cost(cost):
        return False
    total_price = _relay_total_price(cost)
    if total_price is None:
        return False
    # A conversation about a group's shared paper is paid by the group's main manager.
    payer_id = str((getattr(run, "config", None) or {}).get("credit_payer_id") or user.id)
    model = Models.get_model_by_id(model_id)
    model_detail = (
        model.model_dump(exclude_unset=True, exclude_none=True)
        if model is not None
        else {"id": model_id}
    )
    if model_id in WEB_TOOL_MODELS.values():
        tool = next(name for name, identity in WEB_TOOL_MODELS.items() if identity == model_id)
        model_detail = {"id": model_id, "name": WEB_TOOL_NAMES[tool]}
    _credit, created = Credits.add_credit_by_user_id_once(
        AddCreditForm(
            user_id=payer_id,
            amount=-total_price,
            idempotency_key=settlement_key,
            occurred_at=occurred_at,
            detail=SetCreditFormDetail(
                api_path=api_path,
                api_params={"model": model_detail, "agent_run_id": run.id,
                            **({"used_by": str(user.id)} if payer_id != str(user.id) else {})},
                usage={
                    **usage,
                    **cost,
                    "total_cost": float(total_price),
                    "total_price": float(total_price),
                    **({"request_purpose": request_purpose} if request_purpose else {}),
                    "price_source": "new_api",
                },
                desc="updated by Wanglab Harness relay",
            ),
        )
    )
    if not created:
        original = Credits.get_settled_new_api_cost(
            payer_id, str(cost["new_api_request_id"]), settlement_key,
        )
        if original:
            cost.clear()
            cost.update(original)
    return created


def _new_api_log_time(entry: dict) -> int | None:
    """Return a New API consume log's ``created_at`` (epoch seconds), if present."""
    value = entry.get("created_at")
    return value if isinstance(value, int) and value > 0 else None


def _relay_usage_shape(
    *,
    provider_response_id: str | None,
    provider_request_id: str | None,
    request_hash: str,
    normalized: dict,
    include_token_buckets: bool = False,
) -> tuple[dict, str, str]:
    """Return the durable usage payload and dedupe key for one relay call.

    New API's request id remains stable from response headers through final
    reconciliation. Native assistant events are presentation mirrors; the
    settled receipt owns the billing buckets.
    """
    if provider_response_id:
        # Keep provisional receipts cost-only when DSH reports usage as well.
        usage = (
            dict(normalized)
            if include_token_buckets
            else {
                "uncached_input_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
            }
        )
        suffix = provider_response_id
        idempotency_key = canonical_usage_key(provider_request_id or provider_response_id)
    elif provider_request_id:
        usage = normalized
        suffix = provider_request_id
        idempotency_key = canonical_usage_key(provider_request_id)
    else:
        # Without either response identity there is no shared token record;
        # keep the relay row limited to exact cost metadata.
        usage = {
            "uncached_input_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
        }
        suffix = request_hash[:24]
        idempotency_key = f"relay-cost:{suffix}"
    return usage, suffix, idempotency_key


def _new_api_connection_for_endpoint(app: Any, endpoint: str) -> tuple[str, str]:
    """Resolve a persisted endpoint identity to the current provider key.

    API keys are deliberately never written to ``agent_usage``.  A relay
    receipt stores the normalized endpoint only; after a process restart this
    helper matches it against the live connection registry and obtains the
    current key.  Rotating a key therefore does not require rewriting usage
    rows, while an endpoint that was removed remains safely pending.
    """
    target = new_api_endpoint_identity(endpoint)
    if not target:
        return "", ""
    config = getattr(app.state, "config", None)
    urls = getattr(config, "OPENAI_API_BASE_URLS", ()) or ()
    keys = getattr(config, "OPENAI_API_KEYS", ()) or ()
    for index, configured in enumerate(urls):
        if new_api_endpoint_identity(str(configured or "")) != target:
            continue
        try:
            key = keys[index]
        except (IndexError, TypeError):
            key = ""
        return str(configured or ""), str(key or "")
    return "", ""


def _fallback_new_api_endpoint(app: Any, model_id: str) -> str:
    """Find an endpoint for pre-migration rows lacking endpoint metadata."""
    for collection_name in ("MODELS", "OPENAI_MODELS"):
        collection = getattr(app.state, collection_name, None)
        try:
            model = collection.get(model_id) if collection is not None else None
        except (AttributeError, KeyError, TypeError):
            model = None
        if not isinstance(model, dict):
            continue
        try:
            index = int(model.get("urlIdx"))
            urls = getattr(app.state.config, "OPENAI_API_BASE_URLS", ()) or ()
            return str(urls[index] or "")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            continue
    return ""


def _wake_pending_relay_reconcile() -> None:
    """Wake the current loop's batch worker when a new receipt becomes queryable."""

    loop = asyncio.get_running_loop()
    wake = _RELAY_RECONCILE_WAKE_EVENTS.get(loop)
    if wake is None:
        return

    due = loop.time() + (_RELAY_RECONCILE_MIN_AGE_MS / 1000)
    _RELAY_RECONCILE_LATEST_DUE[loop] = due
    timer = _RELAY_RECONCILE_WAKE_TIMERS.get(loop)
    if timer is not None and not timer.cancelled():
        return

    def trigger() -> None:
        _RELAY_RECONCILE_WAKE_TIMERS.pop(loop, None)
        wake.set()
        latest_due = _RELAY_RECONCILE_LATEST_DUE.get(loop)
        if latest_due is None or latest_due <= loop.time():
            _RELAY_RECONCILE_LATEST_DUE.pop(loop, None)
            return
        _RELAY_RECONCILE_WAKE_TIMERS[loop] = loop.call_at(latest_due, trigger)

    _RELAY_RECONCILE_WAKE_TIMERS[loop] = loop.call_at(due, trigger)


async def reconcile_pending_relay_billing_once(
    app: Any, *, limit: int | None = None
) -> int:
    """Reconcile pending New API receipts from durable ``agent_usage`` rows.

    The HTTP request and its detached task can both disappear during a deploy.
    This pass is intentionally driven only by database state, so a fresh
    process can discover the request id, join the authoritative New API log,
    update the same usage row, and apply the same credit idempotency key.
    """
    batch_size = (
        _RELAY_RECONCILE_BATCH_SIZE
        if limit is None
        else min(_RELAY_RECONCILE_BATCH_SIZE, max(1, int(limit)))
    )
    before_ms = int(time.time() * 1000) - _RELAY_RECONCILE_MIN_AGE_MS
    loop = asyncio.get_running_loop()
    async with _RELAY_RECONCILE_LOCK:
        rows = await asyncio.to_thread(
            Agents.list_pending_new_api_usage,
            limit=batch_size,
            before_ms=before_ms,
            after=_RELAY_RECONCILE_CURSORS.get(loop),
        )
        if len(rows) >= batch_size:
            last = rows[-1][0]
            _RELAY_RECONCILE_CURSORS[loop] = (last.created_at, last.id)
        else:
            _RELAY_RECONCILE_CURSORS.pop(loop, None)
        # Resolve endpoint/key first. API keys remain in memory and never enter
        # a receipt or log message.
        groups: dict[tuple[str, str], list[tuple[Any, Any, dict, dict, str]]] = {}
        for usage_row, run in rows:
            provider_usage = (
                dict(usage_row.provider_usage)
                if isinstance(usage_row.provider_usage, dict)
                else {}
            )
            stored_cost = (
                dict(usage_row.cost) if isinstance(usage_row.cost, dict) else {}
            )
            request_id = str(
                provider_usage.get("new_api_request_id")
                or stored_cost.get("new_api_request_id")
                or ""
            ).strip()
            if not request_id:
                continue

            endpoint = str(provider_usage.get("new_api_base_url") or "").strip()
            if not endpoint:
                endpoint = _fallback_new_api_endpoint(app, run.model_id)
            tool_snapshot = provider_usage.get('wanglab_web_tool')
            if isinstance(tool_snapshot, dict):
                connection = resolve_web_tool_connection_ref(
                    app.state.config, tool_snapshot.get('connection_ref', ''),
                )
                if connection is None or new_api_endpoint_identity(connection['url']) != new_api_endpoint_identity(endpoint):
                    continue
                configured_url, api_key = connection['url'], connection['key']
            else:
                configured_url, api_key = _new_api_connection_for_endpoint(app, endpoint)
            if not configured_url:
                log.warning(
                    "Pending New API usage has no configured endpoint: run=%s request=%s endpoint=%s",
                    run.id,
                    request_id,
                    endpoint,
                )
                continue
            groups.setdefault((configured_url, api_key), []).append(
                (usage_row, run, provider_usage, stored_cost, request_id)
            )

        settled = 0
        for (configured_url, api_key), group in groups.items():
            # Tests may inject a resolver. The built-in path uses the exact,
            # token-scoped New API receipt endpoint.
            resolved: dict[str, tuple[dict, Any]] = {}
            if resolve_new_api_usage is not _DEFAULT_RESOLVE_NEW_API_USAGE:
                for usage_row, run, provider_usage, stored_cost, request_id in group:
                    raw_usage = {**provider_usage, **stored_cost}
                    try:
                        resolved[request_id] = await resolve_new_api_usage(
                            raw_usage,
                            base_url=configured_url,
                            api_key=api_key,
                            request_id=request_id,
                        )
                    except Exception:
                        log.exception(
                            "Pending New API usage lookup failed: run=%s request=%s",
                            run.id,
                            request_id,
                        )
            else:
                try:
                    records = await lookup_new_api_billing_batch(
                        base_url=configured_url,
                        api_key=api_key,
                        request_ids=(item[4] for item in group),
                    )
                except Exception:
                    log.exception(
                        "Pending New API batch lookup failed: endpoint=%s",
                        new_api_endpoint_identity(configured_url),
                    )
                    records = {}
                for usage_row, run, provider_usage, stored_cost, request_id in group:
                    record = records.get(request_id)
                    if record is None:
                        continue
                    raw_usage = {**provider_usage, **stored_cost}
                    resolved[request_id] = (
                        merge_new_api_billing_record(
                            raw_usage,
                            record,
                            request_id=request_id,
                        ),
                        record,
                    )

            for usage_row, run, provider_usage, stored_cost, request_id in group:
                result = resolved.get(request_id)
                if result is None:
                    continue
                merged_usage, authoritative = result
                if authoritative is None:
                    continue

                normalized = normalize_usage(merged_usage)
                provider_usage["new_api_log"] = authoritative.log
                provider_usage.pop(NEW_API_BILLING_PENDING, None)
                provider_usage["new_api_request_id"] = request_id
                provider_usage["new_api_billing_source"] = "new_api"
                provider_usage["new_api_base_url"] = new_api_endpoint_identity(
                    configured_url
                )
                # New API owns receipt identity and price. Tool requests
                # always use multiplier 1, independent of the chat model.
                cost = dict(authoritative.cost)
                cost.pop(NEW_API_BILLING_PENDING, None)
                tool_snapshot = provider_usage.get('wanglab_web_tool')
                if isinstance(tool_snapshot, dict):
                    tool = tool_snapshot.get('tool')
                    # Bind the exact consume row to the submitted tool.
                    # Never use a chat-model receipt or current pricing table.
                    if authoritative.log.get('model_name') != WEB_TOOL_MODELS.get(tool):
                        continue
                    cost['web_tool_billing'] = dict(tool_snapshot)
                    cost['new_api_billing_multiplier'] = '1'
                    amount = new_api_billed_cost(cost)
                    if amount is None:
                        continue
                    cost['total_cost'] = cost['total_price'] = float(amount)
                if _relay_total_price(cost) is None:
                    continue
                provider_response_id = usage_row.provider_response_id
                # Replace provisional buckets with New API's settled counters.
                usage, suffix, _computed_key = _relay_usage_shape(
                    provider_response_id=provider_response_id,
                    provider_request_id=request_id,
                    request_hash=hashlib.sha256(
                        f"reconcile:{usage_row.id}".encode("utf-8")
                    ).hexdigest(),
                    normalized=normalized,
                    include_token_buckets=True,
                )
                try:
                    user = await asyncio.to_thread(
                        Users.get_user_by_id,
                        usage_row.user_id,
                    )
                    if user is None:
                        log.warning(
                            "Pending New API usage owner no longer exists: run=%s request=%s",
                            run.id,
                            request_id,
                        )
                        continue
                    settlement_id = request_id or provider_response_id or usage_row.id
                    credit_model_id = str(
                        provider_usage.get("wanglab_credit_model_id") or run.model_id
                    )
                    # Charge first, then clear the durable pending marker. A crash
                    # between these two operations is retried by the next pass;
                    # CreditLog's idempotency key makes the second charge a no-op.
                    await asyncio.to_thread(
                        _settle_relay_credit,
                        user=user,
                        run=run,
                        model_id=credit_model_id,
                        usage=normalized,
                        cost=cost,
                        settlement_key=_relay_credit_key(
                            run.id,
                            settlement_id,
                            provider_usage.get("wanglab_credit_api_path"),
                        ),
                        api_path=str(
                            provider_usage.get("wanglab_credit_api_path")
                            or "/api/v1/wanglab/agents/relay"
                        ),
                        request_purpose=(
                            str(provider_usage["wanglab_request_purpose"])
                            if provider_usage.get("wanglab_request_purpose")
                            else None
                        ),
                        # New API's consume time, so both logs show one time.
                        occurred_at=_new_api_log_time(authoritative.log),
                    )
                    await asyncio.to_thread(
                        Agents.record_usage,
                        run_id=run.id,
                        user_id=usage_row.user_id,
                        provider=usage_row.provider,
                        provider_response_id=provider_response_id,
                        step_key=usage_row.step_key or f"relay:{suffix}",
                        # Reuse the original key so this is an update, not a
                        # second AgentUsage row.
                        idempotency_key=usage_row.idempotency_key,
                        usage=usage,
                        provider_usage=provider_usage,
                        cost=cost,
                    )
                    settled += 1
                except Exception:
                    log.exception(
                        "Pending New API usage settlement failed: run=%s request=%s",
                        run.id,
                        request_id,
                    )
        return settled


async def periodic_pending_relay_billing_reconcile(app: Any) -> None:
    """Keep reconciling pending receipts until application shutdown."""
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()
    _RELAY_RECONCILE_WAKE_EVENTS[loop] = wake
    retry = len(_RELAY_RECONCILE_RETRY_SECONDS)
    try:
        while True:
            wake.clear()
            try:
                count = await reconcile_pending_relay_billing_once(app)
                if count:
                    log.info("Reconciled %d pending New API relay receipt(s)", count)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Pending New API billing reconciliation pass failed")
            # A woken pass starts the short schedule for its new receipt; once
            # it is exhausted, older unresolved rows use the full interval.
            timeout = (_RELAY_RECONCILE_RETRY_SECONDS[retry]
                if retry < len(_RELAY_RECONCILE_RETRY_SECONDS) else _RELAY_RECONCILE_INTERVAL_SECONDS)
            retry += 1
            try:
                await asyncio.wait_for(wake.wait(), timeout=timeout)
                retry = 0
            except TimeoutError:
                pass
    finally:
        if _RELAY_RECONCILE_WAKE_EVENTS.get(loop) is wake:
            _RELAY_RECONCILE_WAKE_EVENTS.pop(loop, None)
        timer = _RELAY_RECONCILE_WAKE_TIMERS.pop(loop, None)
        if timer is not None:
            timer.cancel()
        _RELAY_RECONCILE_LATEST_DUE.pop(loop, None)
        _RELAY_RECONCILE_CURSORS.pop(loop, None)


async def _record_relay_usage(
    *,
    run,
    user_id: str,
    raw_usage: dict,
    provider_response_id: str | None,
    request_hash: str,
    provider_request_id: str | None = None,
    billing_base_url: str = "",
    credit_user: Any = None,
    credit_model_id: str | None = None,
    credit_api_path: str = "",
    request_purpose: str | None = None,
    web_tool_snapshot: dict | None = None,
) -> None:
    provider_request_id = str(provider_request_id or "").strip() or None
    provider_usage = dict(raw_usage) if isinstance(raw_usage, dict) else {}
    # Tool request metadata is server-owned, never provider usage.
    provider_usage.pop('wanglab_web_tool', None)
    provider_usage.pop('wanglab_web_tool_state', None)
    if web_tool_snapshot is not None:
        provider_usage['wanglab_web_tool'] = dict(web_tool_snapshot)
    billing_pending = False
    if request_purpose:
        provider_usage["wanglab_request_purpose"] = request_purpose
    if provider_request_id and billing_base_url:
        # Keep only a non-secret endpoint identity in the durable receipt. The
        # API key is resolved from the current OpenWebUI connection registry by
        # the restart reconciliation worker.
        provider_usage["new_api_base_url"] = new_api_endpoint_identity(billing_base_url)
    if credit_api_path:
        provider_usage["wanglab_credit_api_path"] = str(credit_api_path)[:256]
    if credit_model_id:
        provider_usage["wanglab_credit_model_id"] = str(credit_model_id)[:256]
    if provider_request_id:
        # New API commits its consume row asynchronously.  Persist the
        # request id and a pending receipt immediately; the periodic worker
        # joins the authoritative log after the HTTP response has completed.
        # This is the latency boundary: no network lookup and no balance
        # mutation is allowed on the response coroutine.
        provider_usage["new_api_request_id"] = provider_request_id
        provider_usage["new_api_billing_source"] = "new_api"
        provider_usage[NEW_API_BILLING_PENDING] = True
        normalized = normalize_usage(provider_usage)
        cost = {}
        billing_pending = True
    else:
        normalized = normalize_usage(provider_usage)
        cost = {}
    if not normalized and not cost:
        return
    if not provider_response_id and not provider_request_id and not cost:
        return

    usage, suffix, idempotency_key = _relay_usage_shape(
        provider_response_id=provider_response_id,
        provider_request_id=provider_request_id,
        request_hash=request_hash,
        normalized=normalized,
    )

    async def persist_receipt(receipt_provider_usage: dict, receipt_cost: dict) -> None:
        await asyncio.to_thread(
            Agents.record_usage,
            run_id=run.id,
            user_id=user_id,
            provider=harness_provider_name(
                run.id,
                run.model_id,
                run.protocol,
            ),
            provider_response_id=provider_response_id,
            step_key=f"relay:{suffix}",
            idempotency_key=idempotency_key,
            usage=usage,
            provider_usage=receipt_provider_usage,
            cost=receipt_cost,
        )

    await persist_receipt(provider_usage, cost)
    if billing_pending:
        _wake_pending_relay_reconcile()
    if not billing_pending and credit_user is not None and credit_model_id:
        settlement_id = provider_request_id or provider_response_id or request_hash
        await asyncio.to_thread(
            _settle_relay_credit,
            user=credit_user,
            run=run,
            model_id=credit_model_id,
            usage=normalized,
            cost=cost,
            settlement_key=_relay_credit_key(run.id, settlement_id, credit_api_path),
            api_path=credit_api_path,
            request_purpose=request_purpose,
        )
    # Pending receipts are intentionally left for the durable reconciler.  A
    # process restart therefore cannot lose a charge, and no per-receipt
    # detached lookup can overload New API.


def _responses_transport_error(error: BaseException) -> dict[str, str]:
    if isinstance(error, TimeoutError):
        return {
            "type": "server_error",
            "code": "upstream_timeout",
            "message": "The upstream request timed out before the response completed.",
        }
    return {
        "type": "server_error",
        "code": "upstream_connection_error",
        "message": "The upstream connection closed before the response completed.",
    }


async def _native_relay_stream(
    upstream: aiohttp.ClientResponse,
    capture: _RelayUsageCapture | _AnthropicUsageCapture,
    *,
    run,
    user,
    request_hash: str,
    provider_request_id: str | None,
    billing_base_url: str,
    model_id: str,
    api_path: str,
    request_purpose: str | None,
):
    """Forward native SSE; drain completed HTTP responses and persist even on stop."""
    chunks = upstream.content.iter_any()
    try:
        async for chunk in chunks:
            capture.feed(chunk)
            yield chunk
            if capture.terminal:
                break
    except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, TimeoutError) as error:
        if not isinstance(capture, _ResponsesUsageCapture):
            raise
        # Already forwarded fragments cannot be repaired with a terminal SSE
        # event: completing a partial response.completed could turn a reset
        # into success. Preserve the interrupted HTTP body in that case.
        if capture.buffer or capture.data_lines:
            raise
        if not capture.terminal:
            event = {**_responses_transport_error(error), "type": "error"}
            yield ("\n\nevent: error\ndata: " + json.dumps(event) + "\n\n").encode()
    finally:
        capture.finish()
        # SDKs can disconnect immediately after a terminal event. Let New API
        # finish its response before closing; incomplete requests stop at once.
        with anyio.CancelScope(shield=True):
            try:
                if capture.terminal:
                    try:
                        with anyio.move_on_after(_RELAY_STREAM_DRAIN_SECONDS):
                            async for _ in chunks:
                                pass
                    except (aiohttp.ClientError, TimeoutError):
                        log.debug(
                            "Provider connection failed after terminal event: %s",
                            provider_request_id,
                            exc_info=True,
                        )
            finally:
                upstream.close()
                try:
                    await _record_relay_usage(
                        run=run,
                        user_id=user.id,
                        raw_usage=capture.usage,
                        provider_response_id=capture.response_id,
                        request_hash=request_hash,
                        provider_request_id=provider_request_id,
                        billing_base_url=billing_base_url,
                        credit_user=user,
                        credit_model_id=model_id,
                        credit_api_path=api_path,
                        request_purpose=request_purpose,
                    )
                except AgentRunNotFound:
                    # Chat deletion cascades to runs and receipts. Only late stream
                    # cleanup may discard this receipt without recreating its owner.
                    log.debug("Discarded late stream receipt for a removed run")


async def _remember_relay_request(
    request, upstream, *, run, user, base_url: str, model_id: str,
    api_path: str, request_purpose: str | None,
) -> str | None:
    """Persist the billing identity before a stream or response body can be lost."""
    request_id = _header_value(upstream.headers, NEW_API_REQUEST_ID_HEADER)
    if request_id:
        request.state.new_api_request_id = request_id
        # Rejected HTTP requests have no New API consume receipt. Keep the
        # upstream error intact instead of creating an unresolvable charge.
        if upstream.status >= 400:
            return request_id
        with anyio.CancelScope(shield=True):
            await _record_relay_usage(
                run=run, user_id=user.id, raw_usage={}, provider_response_id=None,
                request_hash=request_id, provider_request_id=request_id,
                billing_base_url=base_url, credit_model_id=model_id,
                credit_api_path=api_path, request_purpose=request_purpose,
            )
    return request_id


def _relay_credit_key(run_id: str, receipt_id: str, api_path: str | None) -> str:
    """Image adapters and their durable receipt settle the same provider charge."""
    prefix = (
        "provider"
        if api_path == "/api/v1/agents/relay/images"
        else f"agent-relay:{run_id}"
    )
    return f"{prefix}:{receipt_id}"


@router.post('/relay/runs/{run_id}/v1/tools/{tool}', include_in_schema=False)
async def harness_web_tool_relay(
    request: Request, run_id: str, tool: str, form_data: dict,
    x_wanglab_agent_run_id: str | None = Header(default=None),
    user=Depends(get_verified_user),
):
    """Forward one authorized Search/Fetch request, independent of the chat model."""
    if tool not in WEB_TOOL_MODELS:
        raise HTTPException(status_code=404, detail='Web tool was not found')
    claims = _relay_claims(request)
    identity = _relay_run_identity(run_id, x_wanglab_agent_run_id)
    if claims.get('agent_run_id') != identity or claims.get('id') != user.id:
        raise HTTPException(status_code=403, detail='Harness relay run identity does not match')
    capabilities = claims.get('web_tools')
    if not isinstance(capabilities, list) or tool not in capabilities:
        raise HTTPException(status_code=403, detail='Web tool is not authorized for this run')
    run = await asyncio.to_thread(Agents.get_run, run_id, user_id=user.id)
    if run is None or not relay_run_eligible(run):
        raise HTTPException(status_code=409, detail='Harness Agent run is not relay-eligible')
    settings = (await asyncio.to_thread(load_billing_settings))[0]
    connection = resolve_web_tool_connection(request.app.state.config, settings)
    if tool not in web_tool_capabilities(request.app.state.config, settings) or connection is None:
        raise HTTPException(status_code=409, detail='Web tool connection is unavailable')
    field = 'query' if tool == 'search' else 'url'
    if not isinstance(form_data.get(field), str) or not form_data[field].strip() or 'model' in form_data:
        raise HTTPException(status_code=422, detail=f'Web tool requires {field} and does not accept model')
    if tool == 'search':
        requested_count = form_data.get('count', settings.web_tools.search.result_count)
        if isinstance(requested_count, bool) or not isinstance(requested_count, int) or not 1 <= requested_count <= 20:
            raise HTTPException(status_code=422, detail='Search count must be an integer between 1 and 20')
        form_data = {**form_data, 'count': min(requested_count, settings.web_tools.search.result_count)}
    ensure_sufficient_credit(str(user.id), request=request, metadata={
        'chat_id': getattr(run, 'chat_id', None), 'message_id': getattr(run, 'message_id', None),
    })
    snapshot = web_tool_request_snapshot(settings, tool)
    api_path = f'/api/v1/wanglab/agents/relay/runs/{run_id}/v1/tools/{tool}'
    request_hash = hashlib.sha256(json.dumps(form_data, sort_keys=True).encode()).hexdigest()
    upstream = None
    try:
        session = await _get_relay_http_session()
        base = connection['url'].rstrip('/')
        if not base.endswith('/v1'):
            base += '/v1'
        upstream = await session.post(
            f'{base}/tools/{tool}', json=form_data,
            headers={'Authorization': f"Bearer {connection['key']}",
                     'Content-Type': 'application/json', 'Accept-Encoding': 'identity'},
            ssl=AIOHTTP_CLIENT_SESSION_SSL, allow_redirects=False,
            **({'timeout': aiohttp.ClientTimeout(total=settings.web_tools.search.timeout_seconds,
                                                connect=min(10, settings.web_tools.search.timeout_seconds))}
               if tool == 'search' else {}),
        )
        request_id = _header_value(upstream.headers, NEW_API_REQUEST_ID_HEADER)
        async def remember():
            if request_id and upstream.status == 200:
                with anyio.CancelScope(shield=True):
                    await _record_relay_usage(
                        run=run, user_id=user.id, raw_usage={}, web_tool_snapshot=snapshot,
                        provider_response_id=None, request_hash=request_hash,
                        provider_request_id=request_id, billing_base_url=connection['url'],
                        credit_model_id=WEB_TOOL_MODELS[tool], credit_api_path=api_path,
                        request_purpose=f'web-{tool}',
                    )
        try:
            raw = await upstream.read()
        except (aiohttp.ClientError, TimeoutError, asyncio.CancelledError):
            # A lost response can still have a consume row. Preserve its
            # request identity for the existing durable reconciler.
            await remember()
            raise
        if upstream.status == 200:
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError):
                await remember()
                raise HTTPException(status_code=502, detail='Web tool returned invalid JSON')
            if billable_web_tool_response(tool, payload):
                if not request_id:
                    raise HTTPException(status_code=502, detail='Web tool billing identity is unavailable')
                await remember()
            else:
                # New API refunds empty results and does not create a consume
                # log. This terminal receipt must never enter reconciliation.
                receipt_id = request_id or f'free:{time.time_ns()}'
                await asyncio.to_thread(Agents.record_usage,
                    run_id=run.id, user_id=user.id, provider='deepseek-tools',
                    provider_response_id=None, step_key=f'relay:{receipt_id}',
                    idempotency_key=canonical_usage_key(receipt_id), usage={},
                    provider_usage={'wanglab_web_tool': snapshot, 'wanglab_web_tool_state': 'free',
                                    'new_api_request_id': receipt_id,
                                    'wanglab_credit_model_id': WEB_TOOL_MODELS[tool]},
                    cost={'web_tool_free': True, 'total_cost': 0, 'total_price': 0},
                )
        return Response(content=raw, status_code=upstream.status, headers=_relay_headers(upstream.headers))
    except (aiohttp.ClientError, TimeoutError) as error:
        raise HTTPException(status_code=502, detail='Web tool upstream request failed') from error
    finally:
        if upstream is not None:
            upstream.release()


def _capture_json_response(response: Any) -> tuple[dict, str | None]:
    if isinstance(response, list) and len(response) == 1:
        response = response[0]
    if isinstance(response, JSONResponse):
        try:
            response = json.loads(response.body)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}, None
    if not isinstance(response, dict):
        return {}, None
    response_id = response.get("provider_response_id") or response.get("id")
    usage = response.get("usage")
    return (
        usage if isinstance(usage, dict) else {},
        str(response_id) if response_id not in {None, ""} else None,
    )


def _dsh_native_openai_relay_enabled(model: dict) -> bool:
    """Return whether DSH owns the OpenAI-compatible wire contract.

    The DSH pi-ai adapter emits the complete provider request for the
    ``openai-completions`` protocol.  Re-running that payload through the
    legacy OpenWebUI completion helper would rebuild history, tools, and
    reasoning parameters and would also bypass DSH's cache/replay semantics.
    A catalog model must resolve to the DSH ``openai-completions`` protocol.
    Unknown explicit provider types are rejected rather than being treated as
    OpenAI-compatible.  The historical ``dsh_native_relay`` flag is ignored:
    it represented a temporary OpenWebUI relay migration path that no longer
    exists.  A catalog row selecting this protocol is therefore always native
    DSH, or it is rejected before a provider request is made.
    """

    if not isinstance(model, dict):
        return False
    try:
        protocol = protocol_for_model(model)
    except UnsupportedModelProtocol:
        # An explicit provider value without a DSH adapter is never allowed
        # to fall through to the generic OpenAI helper.
        return False
    if protocol != "openai-completions":
        return False
    return True


def _native_openai_request_url(url: str) -> str:
    """Append the chat resource before a configured gateway query string."""

    base = _normalize_openai_api_base_url(url)
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path = f"{path}/chat/completions"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def _openai_relay_payload(form_data: dict, upstream_model: str) -> dict:
    """Return DSH's OpenAI-compatible request with only model mapping.

    The request has already been serialized by DSH's pi-ai adapter.  WangH
    must not remove ``metadata`` or normalize any provider field here: those
    fields can carry adapter-owned cache/replay/tool state and may grow with
    a newer DSH release.  A shallow copy is enough because no nested value is
    mutated by this relay.
    """

    payload = dict(form_data)
    payload["model"] = upstream_model
    return payload


def _relay_catalog_model_id(model: dict, model_id: str) -> str:
    """Return the provider id attached to an authorized model-page alias."""

    return _catalog_model_id(model, model_id)


def _native_openai_provider_model(
    provider_models: dict,
    *,
    lookup_id: str,
    model_id: str,
    model: dict,
) -> dict | None:
    """Resolve a relay connection for either a provider id or display alias."""

    catalog_model_id = _relay_catalog_model_id(model, model_id)
    for candidate_id in (lookup_id, catalog_model_id, model_id):
        candidate = provider_models.get(candidate_id)
        if isinstance(candidate, dict) and "urlIdx" in candidate:
            return candidate
    # ``get_all_models`` attaches the provider route to managed display aliases.
    # OPENAI_MODELS intentionally retains only the provider's original ids.
    if isinstance(model, dict) and "urlIdx" in model:
        return model
    return None


def _native_openai_upstream_model(
    api_config: dict,
    *,
    model_id: str,
    model: dict,
) -> str:
    """Map a model-page alias back to the exact configured provider id."""

    catalog_model_id = _relay_catalog_model_id(model, model_id)
    api_type = str(api_config.get("api_type") or "").strip().lower()
    models = connection_model_source(api_config)
    mapping = resolve_connection_model(api_type, models, catalog_model_id)
    if mapping is None and catalog_model_id != model_id:
        mapping = resolve_connection_model(api_type, models, model_id)
    return str((mapping or {}).get("model") or catalog_model_id or model_id)


def _native_resource_url(base: str, resource: str) -> str:
    """Append one native provider resource before a gateway query string."""

    parts = urlsplit(str(base or ""))
    path = parts.path.rstrip("/")
    suffix = str(resource or "").strip("/")
    if suffix and not path.endswith(f"/{suffix}"):
        path = f"{path}/{suffix}" if path else f"/{suffix}"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


async def _native_openai_completions_relay(
    request: Request,
    form_data: dict,
    run,
    model: dict,
    user,
    *,
    request_purpose: str | None,
) -> Response | StreamingResponse:
    """Forward the DSH OpenAI-completions payload without legacy rewriting."""

    model_id = str(run.model_id)
    url, key, api_config, upstream_model = await _resolve_native_relay_connection(
        request,
        model_id,
        model=model,
        expected_protocol="openai-completions",
        label="OpenAI Chat Completions",
    )

    payload = _openai_relay_payload(form_data, upstream_model)
    request_hash = hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    headers, cookies = await get_headers_and_cookies(
        request,
        url,
        key,
        api_config,
        request.state.metadata,
        user=user,
    )
    headers["Accept-Encoding"] = "identity"
    request_url = _native_openai_request_url(url)

    session = await _get_relay_http_session()
    upstream: aiohttp.ClientResponse | None = None
    streaming = False
    try:
        upstream = await session.post(
            request_url,
            json=payload,
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
            allow_redirects=False,
        )
        response_headers = _relay_headers(upstream.headers)
        provider_request_id = await _remember_relay_request(
            request, upstream, run=run, user=user, base_url=url, model_id=model_id,
            api_path="/api/v1/agents/relay/chat/completions", request_purpose=request_purpose,
        )
        is_sse = "text/event-stream" in upstream.headers.get("Content-Type", "")
        if upstream.status < 400 and is_sse:
            streaming = True
            capture = _RelayUsageCapture()
            response_headers.pop("content-length", None)

            return StreamingResponse(
                _native_relay_stream(
                    upstream,
                    capture,
                    run=run,
                    user=user,
                    request_hash=request_hash,
                    provider_request_id=provider_request_id,
                    billing_base_url=url,
                    model_id=run.model_id,
                    api_path="/api/v1/agents/relay/chat/completions",
                    request_purpose=request_purpose,
                ),
                status_code=upstream.status,
                headers=response_headers,
                media_type=None,
            )

        raw = await upstream.read()
        if upstream.status < 400:
            try:
                payload_value = json.loads(raw)
            except (TypeError, ValueError, json.JSONDecodeError):
                payload_value = {}
            usage, provider_response_id = _capture_json_response(payload_value)
            provider_response_id = provider_response_id or provider_request_id
            await _record_relay_usage(
                run=run,
                user_id=user.id,
                raw_usage=usage,
                provider_response_id=provider_response_id,
                request_hash=request_hash,
                provider_request_id=provider_request_id,
                billing_base_url=url,
                credit_user=user,
                credit_model_id=run.model_id,
                credit_api_path="/api/v1/agents/relay/chat/completions",
                request_purpose=request_purpose,
            )
        return Response(
            content=raw, status_code=upstream.status, headers=response_headers
        )
    finally:
        if not streaming and upstream is not None:
            upstream.close()


async def _collect_image_completion(response, result: dict) -> dict:
    """Collect the configured image adapter's JSON or Chat Completions stream."""
    from open_webui.utils.anthropic import _complete_sse_frames
    from open_webui.utils.middleware import get_response_data
    from open_webui.utils.responses_api import _parse_sse_frame

    if not isinstance(response, StreamingResponse):
        _, data = get_response_data(response)
        if getattr(response, "status_code", 200) >= 400:
            raise HTTPException(
                response.status_code, detail=data or "Image provider failed"
            )
        if not isinstance(data, dict):
            raise HTTPException(502, detail="Image provider returned an invalid response")
        result.update(data)
        return result

    result["choices"] = [{"message": {"role": "assistant", "content": []}}]
    message = result["choices"][0]["message"]
    text_parts = []
    finished = False
    async with aclosing(_complete_sse_frames(response.body_iterator)) as frames:
        async for frame in frames:
            if frame.strip() == "data: [DONE]":
                finished = True
                # Native adapters append their final usage after the provider marker.
                continue
            event = _parse_sse_frame(frame)
            if not event:
                continue
            choices = event.get("choices") or []
            for key in ("id", "model", "created", "provider_response_id"):
                if key in event and (choices or not result.get(key)):
                    result[key] = event[key]
            if isinstance(event.get("usage"), dict):
                result["usage"] = {**result.get("usage", {}), **event["usage"]}
            if isinstance(event.get("output"), list):
                result["output"] = event["output"]
            if event.get("error"):
                raise HTTPException(502, detail=event["error"])
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or choice.get("message") or {}
            content = delta.get("content")
            if isinstance(content, str):
                text_parts.append(content)
            elif isinstance(content, list):
                message["content"].extend(content)
            message["content"].extend(delta.get("images") or [])
            if choice.get("finish_reason"):
                result["choices"][0]["finish_reason"] = choice["finish_reason"]
                finished = True
    if not finished:
        raise HTTPException(502, detail="Image provider stream ended before completion")
    message["content"].insert(0, {"type": "text", "text": "".join(text_parts)})
    return result


def _image_completion_content(request, data: dict, metadata: dict, user) -> str:
    from open_webui.utils.files import (
        MARKDOWN_IMAGE_URL_PATTERN,
        normalize_generated_image_text,
    )
    from open_webui.utils.middleware import (
        process_assistant_output_images,
        serialize_output,
    )

    output = list(data.get("output") or [])
    choices = data.get("choices") or []
    message = choices[0].get("message", {}) if choices else {}
    content = message.get("content") or []
    parts = (
        [{"type": "output_text", "text": content}]
        if isinstance(content, str)
        else [
            {**part, "type": "output_text"}
            if part.get("type") == "text"
            else dict(part)
            for part in content
            if isinstance(part, dict)
        ]
    )
    parts.extend(message.get("images") or [])
    if parts and not output:
        output.append({"type": "message", "role": "assistant", "content": parts})
    output.extend(data.get("data") or [])
    for item in output:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if (
                isinstance(part, dict)
                and part.get("type") in {"text", "output_text"}
                and isinstance(part.get("text"), str)
            ):
                part["type"] = "output_text"
                part["text"] = normalize_generated_image_text(part["text"])
    process_assistant_output_images(
        request, output, metadata, user, localize_external=True, add_download_links=True
    )
    content = serialize_output(output).strip()
    for match in MARKDOWN_IMAGE_URL_PATTERN.finditer(content):
        image_url = urlsplit(match.group(2))
        if image_url.scheme or image_url.netloc or not re.fullmatch(
            r"/api/v1/files/[^/]+/content/?", image_url.path
        ):
            raise HTTPException(502, detail="Generated image could not be saved to the server. Please try again.")
    return content


async def _execute_image_generation_payload(
    request, form_data: dict, run, user, *, model_id: str | None = None,
    request_hash: str | None = None,
) -> tuple[dict, str]:
    """Share generation, localization, storage and receipts across image callers."""
    from open_webui.utils.files import (
        get_conversation_workspace_target,
        save_generated_images_to_workspace,
    )
    from open_webui.utils.middleware import (
        convert_url_images_to_base64,
        trim_image_model_messages,
    )

    model_id = model_id or run.model_id
    data = {}
    metadata = request.state.metadata
    payload = {
        "model": model_id,
        "stream": False,
        "metadata": metadata,
        **({"image_generation": metadata["image_generation"]} if "image_generation" in metadata else {}),
        "messages": trim_image_model_messages([
            message for message in form_data.get("messages", [])
            if message.get("role") in {"user", "assistant"}
        ]),
    }
    payload = await convert_url_images_to_base64(payload, user)
    request.state.image_workspace_target = await asyncio.to_thread(
        get_conversation_workspace_target, metadata, user
    )
    request.state.generated_image_files = []
    request.state.credit_idempotency_prefix = "provider"
    try:
        response = await generate_image_completion(request, payload, user)
        await _collect_image_completion(response, data)
        if data.get("error"):
            raise HTTPException(502, detail=data["error"])
    finally:
        raw_usage, response_id = _capture_json_response(data)
        request_id = getattr(
            request.state, "new_api_request_id", None
        ) or raw_usage.get("new_api_request_id")
        # Persist issued requests even on cancellation. Native image adapters
        # and reconciliation share the provider settlement key.
        with anyio.CancelScope(shield=True):
            await _record_relay_usage(
                run=run,
                user_id=user.id,
                raw_usage=raw_usage,
                provider_response_id=response_id,
                provider_request_id=request_id,
                request_hash=request_hash or run.id,
                billing_base_url=getattr(request.state, "provider_base_url", ""),
                credit_user=user,
                credit_model_id=model_id,
                credit_api_path="/api/v1/agents/relay/images",
            )
    content = await asyncio.to_thread(
        _image_completion_content, request, data, metadata, user
    )
    if not content:
        raise HTTPException(502, detail="Image provider returned no content")
    await save_generated_images_to_workspace(request, user)
    return data, content


def _image_chat_completion_relay(request, form_data: dict, run, user):
    """Run native image generation inside DSH's cancellable message stream."""

    async def stream():
        try:
            data, content = await _execute_image_generation_payload(
                request, form_data, run, user
            )
            result = {
                **{
                    key: data[key]
                    for key in ("id", "model", "created", "provider_response_id")
                    if key in data
                },
                "object": "chat.completion.chunk",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": content},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {json.dumps(result, ensure_ascii=False)}\n\n"
            choices = data.get("choices") or [{}]
            result["choices"] = [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": choices[0].get("finish_reason") or "stop",
                }
            ]
            if isinstance(data.get("usage"), dict):
                result["usage"] = data["usage"]
            yield f"data: {json.dumps(result, ensure_ascii=False)}\n\ndata: [DONE]\n\n"
        except HTTPException as error:
            detail = error.detail
            message = (
                detail
                if isinstance(detail, str)
                else json.dumps(detail, ensure_ascii=False)
            )
            event = {"error": {"message": message, "code": error.status_code}}
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception:
            log.exception("Harness image generation failed for run %s", run.id)
            yield 'data: {"error":{"message":"Image generation failed","code":502}}\n\n'

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


IMAGE_TOOL_ARGUMENTS = ("prompt", "reference_image_ids", "aspect_ratio")
IMAGE_TOOL_MAX_RETURNED_BYTES = 50 * 1024 * 1024


def generated_image_data(images: object, user) -> list[dict]:
    """Read the user's generated image files so DSH can show them to the model.

    The bytes are attached to the executor response only; durable receipts keep
    file ids, and DSH stores the model copy in its own attachment store.
    """
    import base64

    from open_webui.storage.provider import Storage

    data = []
    for image in images if isinstance(images, list) else []:
        file_id = image.get("id") if isinstance(image, dict) else None
        if not isinstance(file_id, str):
            continue
        file = Files.get_file_by_id_and_user_id(file_id, str(user.id))
        content_type = str(((file.meta or {}) if file else {}).get("content_type") or "")
        if file is None or content_type not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
            continue
        try:
            with open(Storage.get_file(file.path), "rb") as handle:
                raw = handle.read(IMAGE_TOOL_MAX_RETURNED_BYTES + 1)
        except Exception as error:
            log.warning("Generated image %s is unreadable for the model copy: %s", file_id, error)
            continue
        if raw and len(raw) <= IMAGE_TOOL_MAX_RETURNED_BYTES:
            data.append({
                "id": file_id, "media_type": content_type,
                "data": base64.b64encode(raw).decode("ascii"),
            })
    return data


IMAGE_TOOL_NATIVE_MODEL = "gpt-image-2.5-flare"
IMAGE_TOOL_MODELS = frozenset((IMAGE_TOOL_NATIVE_MODEL, "gpt-image-2.6-flare", "nano-banana-2.1", "nano-banana-3"))


def _image_tool_models(request: Request, user) -> dict[str, dict]:
    """Return the image models this account may use, in catalog order."""

    from open_webui.routers.dsh_web import _authorized_model_catalog

    return {
        model_id: model
        for model_id, model in _authorized_model_catalog(request, user).items()
        if isinstance(model, dict) and is_image_model(model)
        and (model.get("catalogModelId") or model_id) in IMAGE_TOOL_MODELS
    }


def _image_tool_choice(models: dict[str, dict], saved: str | None) -> tuple[str | None, str | None]:
    """Pick the tool's model and report a saved choice that had to be replaced.

    The saved model wins while it is an authorized image model. Otherwise the
    native default, then a managed alias of it, then the first authorized
    image model is used; ``None`` means the account has no image model.
    """

    if saved and saved in models:
        return saved, None
    aliases = sorted(
        model_id for model_id, model in models.items()
        if model.get("catalogModelId") == IMAGE_TOOL_NATIVE_MODEL
    )
    candidates = [IMAGE_TOOL_NATIVE_MODEL] if IMAGE_TOOL_NATIVE_MODEL in models else []
    candidates += aliases + list(models)
    return (candidates[0] if candidates else None), (saved or None)


def _image_tool_resolutions(model: dict | None) -> list[str]:
    from open_webui.utils.image_generation import DEFAULT_IMAGE_RESOLUTIONS, image_generation_catalog

    return image_generation_catalog(model)["resolutions"] or list(DEFAULT_IMAGE_RESOLUTIONS)


def _clamp_image_resolution(saved: str, supported: list[str]) -> str:
    """Use the highest supported resolution that does not exceed the saved one."""
    from open_webui.utils.image_generation import IMAGE_RESOLUTIONS

    limit = IMAGE_RESOLUTIONS.index(saved) if saved in IMAGE_RESOLUTIONS else 0
    allowed = [value for value in supported if IMAGE_RESOLUTIONS.index(value) <= limit]
    return allowed[-1] if allowed else supported[0]


def user_image_tool_preference(user) -> tuple[str | None, str]:
    """Read the saved image tool model and default resolution.

    ``wangh.image_tool`` is authoritative once saved; before that the earlier
    ``ui.imageToolModel`` value is honored. Unknown resolutions read as 1K.
    """
    from open_webui.utils.image_generation import IMAGE_RESOLUTIONS

    settings = getattr(user, "settings", None)
    if hasattr(settings, "model_dump"):
        settings = settings.model_dump()
    settings = settings if isinstance(settings, dict) else {}
    wangh = settings.get("wangh") if isinstance(settings.get("wangh"), dict) else {}
    saved = wangh.get("image_tool")
    if isinstance(saved, dict):
        model, resolution = saved.get("model"), saved.get("resolution")
    else:
        ui = settings.get("ui") if isinstance(settings.get("ui"), dict) else {}
        model, resolution = ui.get("imageToolModel"), None
    model = model if isinstance(model, str) and model else None
    return model, resolution if resolution in IMAGE_RESOLUTIONS else "1K"


async def execute_image_generation_tool(
    request: Request, run, user, arguments: dict, *, call_id: str
) -> dict:
    """Generate an image for the native Harness image tool.

    References are deliberately file ids, resolved through the ownership-aware
    Files table. Provider URLs and arbitrary paths never enter the tool payload.
    """
    from open_webui.utils.files import MARKDOWN_IMAGE_URL_PATTERN
    from open_webui.utils.image_generation import IMAGE_ASPECT_RATIOS, normalize_image_options

    if not isinstance(arguments, dict) or set(arguments) - set(IMAGE_TOOL_ARGUMENTS):
        raise HTTPException(400, detail="Image tool accepts only " + ", ".join(IMAGE_TOOL_ARGUMENTS))
    prompt = arguments.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(400, detail="Image prompt is required")
    # The shared adapter expands Markdown images into references; require
    # every reference to pass the ownership check below instead.
    if MARKDOWN_IMAGE_URL_PATTERN.search(prompt):
        raise HTTPException(400, detail="Use reference_image_ids for image references")
    reference_ids = arguments.get("reference_image_ids", [])
    if not isinstance(reference_ids, list) or any(
        not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", item)
        for item in reference_ids
    ):
        raise HTTPException(400, detail="reference_image_ids must be a list of file ids")
    if len(reference_ids) > 16 or len(set(reference_ids)) != len(reference_ids):
        raise HTTPException(400, detail="Too many or duplicate reference images")
    aspect_ratio = arguments.get("aspect_ratio", "auto")
    if aspect_ratio not in IMAGE_ASPECT_RATIOS:
        raise HTTPException(400, detail="aspect_ratio must be one of " + ", ".join(IMAGE_ASPECT_RATIOS))

    # The account's settings choose the model and resolution; the calling
    # model only supplies the prompt, references and aspect ratio.
    saved_model, saved_resolution = user_image_tool_preference(user)
    selected_model, fallback_from = _image_tool_choice(
        _image_tool_models(request, user), saved_model
    )
    if selected_model is None:
        raise HTTPException(404, detail="No image model is available for this account")
    model_id, model = await _resolve_authorized_relay_model(request, user, selected_model)
    if not is_image_model(model):
        raise HTTPException(409, detail="Image tool model is not configured for images")
    if not BYPASS_MODEL_ACCESS_CONTROL and (
        user.role != "admin" or not BYPASS_ADMIN_ACCESS_CONTROL
    ):
        try:
            check_model_access(user, model, model_info=Models.get_model_by_id(model_id))
        except Exception as error:
            raise HTTPException(404, detail="Harness relay model was not found") from error
    ensure_sufficient_credit(
        str(user.id), request=request,
        metadata={"chat_id": run.chat_id, "message_id": run.message_id},
    )

    image_parts = []
    for file_id in reference_ids:
        file = await asyncio.to_thread(
            Files.get_file_by_id_and_user_id, file_id, str(user.id)
        )
        if file is None:
            raise HTTPException(404, detail="Reference image was not found")
        content_type = str((file.meta or {}).get("content_type") or "")
        if not content_type.startswith("image/"):
            raise HTTPException(400, detail="Reference files must be images")
        image_parts.append({
            "type": "image_url",
            "image_url": {"url": f"/api/v1/files/{file_id}/content"},
        })

    payload = load_agent_run_payload(run.id)
    run_metadata = payload.get("metadata") or {}
    request.state.metadata = _relay_metadata(run, run_metadata, str(user.id))
    # Clamp to what this model offers, as the provider route does again.
    image_options = normalize_image_options(
        {
            "resolution": _clamp_image_resolution(saved_resolution, _image_tool_resolutions(model)),
            "aspectRatio": aspect_ratio,
        },
        model=model,
    )
    request.state.metadata["image_generation"] = image_options
    message_parts = [{"type": "text", "text": prompt.strip()}, *image_parts]
    _, content = await _execute_image_generation_payload(
        request,
        {"messages": [{"role": "user", "content": message_parts}]},
        run,
        user,
        model_id=model_id,
        request_hash=f"{run.id}:image-tool:{call_id}",
    )
    images = []
    for match in MARKDOWN_IMAGE_URL_PATTERN.finditer(content):
        file_id = urlsplit(match.group(2)).path.split("/")[4]
        if not any(item.get("id") == file_id for item in images):
            images.append({"id": file_id, "url": f"/api/v1/files/{file_id}/content"})
    if not images:
        raise HTTPException(502, detail="Image provider returned no image")
    return {
        "model": model_id,
        "resolution": image_options["resolution"],
        "aspect_ratio": image_options["aspectRatio"],
        **({"fallback_from": fallback_from} if fallback_from else {}),
        "content": content,
        "images": images,
    }


@router.post("/relay/runs/{run_id}/v1/chat/completions", include_in_schema=False)
@router.post("/relay/runs/{run_id}/chat/completions", include_in_schema=False)
@router.post("/relay/v1/chat/completions", include_in_schema=False)
@router.post("/relay/chat/completions", include_in_schema=False)
async def harness_chat_completion_relay(
    request: Request,
    form_data: dict,
    x_wanglab_agent_run_id: str | None = Header(default=None),
    user=Depends(get_verified_user),
    *,
    run_id: str | None = None,
):
    request_purpose = _relay_request_purpose(request)
    run, model, _direct = await _relay_run_and_model(
        request,
        user,
        requested_model=form_data.get("model"),
        run_header=_relay_run_identity(run_id, x_wanglab_agent_run_id),
    )
    if is_image_model(model):
        return _image_chat_completion_relay(request, form_data, run, user)
    # DSH's OpenAI-compatible adapter owns the canonical request shape. There
    # is intentionally no WangH/OpenWebUI payload-rewrite fallback here: a
    # model that is not explicitly represented by this native protocol must be
    # fixed in the catalog before a run can be admitted.
    protocol = _relay_protocol(run)
    if protocol != "openai-completions":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Harness Chat Completions requires the DSH native protocol",
        )
    if not _dsh_native_openai_relay_enabled(model):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Harness model is not configured with a DSH native OpenAI adapter",
        )
    return await _native_openai_completions_relay(
        request,
        form_data,
        run,
        model,
        user,
        request_purpose=request_purpose,
    )


def _gemini_native_base_url(url: str) -> str:
    """Normalize a configured Gemini endpoint to its v1beta resource root."""

    base = str(url or "").strip()
    if not base:
        return ""
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if path.endswith("/v1beta"):
        normalized_path = path
    elif path.endswith("/v1"):
        normalized_path = f"{path[:-3]}/v1beta"
    else:
        normalized_path = f"{path}/v1beta"
    return urlunsplit((parts.scheme, parts.netloc, normalized_path, parts.query, ""))


def _gemini_native_request_url(base_url: str, upstream_model: str, method: str) -> str:
    """Append a Gemini resource before any configured gateway query string."""

    parts = urlsplit(base_url)
    path = f"{parts.path.rstrip('/')}/models/{upstream_model}:{method}"
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() != "alt"
    ]
    if method == "streamGenerateContent":
        query.append(("alt", "sse"))
    return urlunsplit(
        (parts.scheme, parts.netloc, path, urlencode(query, doseq=True), "")
    )


def _gemini_relay_payload(form_data: dict) -> dict:
    """Return DSH's native Gemini request without provider-field conversion."""

    return dict(form_data)


async def _gemini_upstream(
    request: Request, model_id: str, *, model: dict | None = None
) -> tuple[str, str, dict, str]:
    """Resolve the configured Gemini connection without rewriting its payload."""

    url, key, api_config, upstream_model = await _resolve_native_relay_connection(
        request,
        model_id,
        model=model,
        expected_protocol="google-generative-ai",
        label="Gemini",
    )
    native_url = _gemini_native_base_url(url)
    if not native_url:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Harness Gemini relay connection is invalid",
        )
    return native_url, key, api_config, upstream_model


@router.post(
    "/relay/runs/{run_id}/v1beta/models/{model_path:path}",
    include_in_schema=False,
)
@router.post(
    "/relay/runs/{run_id}/v1/models/{model_path:path}",
    include_in_schema=False,
)
@router.post(
    "/relay/runs/{run_id}/models/{model_path:path}",
    include_in_schema=False,
)
@router.post("/relay/v1beta/models/{model_path:path}", include_in_schema=False)
@router.post("/relay/v1/models/{model_path:path}", include_in_schema=False)
@router.post("/relay/models/{model_path:path}", include_in_schema=False)
async def harness_gemini_native_relay(
    model_path: str,
    request: Request,
    form_data: dict,
    x_wanglab_agent_run_id: str | None = Header(default=None),
    user=Depends(get_verified_user),
    *,
    run_id: str | None = None,
):
    """Proxy DSH's native Gemini contents/parts request byte-for-byte.

    The DSH pi-ai adapter owns conversion, tool/thought signatures, streaming
    events and response replay. WangH only resolves the tenant/model
    connection and records provider usage for New API billing.
    """

    model_resource, separator, action = str(model_path or "").rpartition(":")
    if not separator or action not in {
        "generateContent",
        "streamGenerateContent",
    }:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Harness Gemini relay method is invalid",
        )
    requested_model = model_resource.strip()
    if requested_model.startswith("models/"):
        requested_model = requested_model[len("models/") :]
    run, model, _direct = await _relay_run_and_model(
        request,
        user,
        requested_model=requested_model,
        run_header=_relay_run_identity(run_id, x_wanglab_agent_run_id),
    )
    if _relay_protocol(run) != "google-generative-ai":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Harness relay protocol does not match Gemini native API",
        )

    relay_model_id = str(model.get("id") or requested_model)
    url, key, api_config, upstream_model = await _gemini_upstream(
        request, relay_model_id, model=model
    )
    payload = _gemini_relay_payload(form_data)
    request_hash = hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode()
    ).hexdigest()
    headers = _build_gemini_headers(key, api_config, user=user)
    headers["Accept-Encoding"] = "identity"
    method = action
    upstream_url = _gemini_native_request_url(url, upstream_model, method)

    session: aiohttp.ClientSession | None = None
    upstream: aiohttp.ClientResponse | None = None
    streaming = False
    try:
        session = await _get_relay_http_session()
        upstream = await session.post(
            upstream_url,
            json=payload,
            headers=headers,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )
        response_headers = _relay_headers(upstream.headers)
        is_sse = "text/event-stream" in upstream.headers.get("Content-Type", "")
        provider_request_id = await _remember_relay_request(
            request, upstream, run=run, user=user, base_url=url, model_id=relay_model_id,
            api_path="/api/v1/agents/relay/v1beta/models", request_purpose=_relay_request_purpose(request),
        )
        request.state.credit_idempotency_prefix = f"agent-relay:{run.id}"
        if upstream.status < 400 and is_sse:
            streaming = True
            capture = _GeminiUsageCapture()

            return StreamingResponse(
                _native_relay_stream(
                    upstream,
                    capture,
                    run=run,
                    user=user,
                    request_hash=request_hash,
                    provider_request_id=provider_request_id,
                    billing_base_url=url,
                    model_id=relay_model_id,
                    api_path="/api/v1/agents/relay/v1beta/models",
                    request_purpose=_relay_request_purpose(request),
                ),
                status_code=upstream.status,
                headers=response_headers,
                media_type=None,
            )

        raw = await upstream.read()
        if upstream.status < 400:
            capture = _GeminiUsageCapture()
            try:
                capture.capture_payload(json.loads(raw))
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            await _record_relay_usage(
                run=run,
                user_id=user.id,
                raw_usage=capture.usage,
                provider_response_id=capture.response_id,
                request_hash=request_hash,
                provider_request_id=provider_request_id,
                billing_base_url=url,
                credit_user=user,
                credit_model_id=relay_model_id,
                credit_api_path="/api/v1/agents/relay/v1beta/models",
                request_purpose=_relay_request_purpose(request),
            )
        return Response(
            content=raw, status_code=upstream.status, headers=response_headers
        )
    finally:
        if not streaming and upstream is not None:
            upstream.close()


async def _anthropic_upstream(
    request: Request, model_id: str, *, model: dict | None = None
) -> tuple[str, str, dict, str]:
    """Resolve an authorized model-page alias to its Anthropic connection."""

    return await _resolve_native_relay_connection(
        request,
        model_id,
        model=model,
        expected_protocol="anthropic-messages",
        label="Anthropic Messages",
    )


@router.post("/relay/runs/{run_id}/v1/messages", include_in_schema=False)
@router.post("/relay/runs/{run_id}/messages", include_in_schema=False)
@router.post("/relay/v1/messages", include_in_schema=False)
@router.post("/relay/messages", include_in_schema=False)
async def harness_anthropic_messages_relay(
    request: Request,
    form_data: dict,
    x_wanglab_agent_run_id: str | None = Header(default=None),
    user=Depends(get_verified_user),
    *,
    run_id: str | None = None,
):
    request_purpose = _relay_request_purpose(request)
    requested_model = form_data.get("model")
    run, model, direct = await _relay_run_and_model(
        request,
        user,
        requested_model=requested_model,
        run_header=_relay_run_identity(run_id, x_wanglab_agent_run_id),
    )
    protocol = _relay_protocol(run)
    deepseek_search = False
    if protocol == "openai-completions" and _is_deepseek_catalog_model(model):
        claims = _relay_claims(request)
        deepseek_search = (
            claims.get("search_protocol") == "anthropic-messages"
            and claims.get("search_family") == "deepseek"
            and claims.get("search_model_id") in {run.model_id, requested_model}
            and claims.get("search_uses_run_model") is True
            and isinstance(form_data.get("tools"), list)
            and any(
                isinstance(tool, dict)
                and tool.get("type") == "web_search_20250305"
                and tool.get("name") == "web_search"
                for tool in form_data["tools"]
            )
        )
    if protocol != "anthropic-messages" and not deepseek_search:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Harness relay protocol does not match Anthropic Messages",
        )
    if direct:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Server-side Anthropic relay is unavailable for a browser-only connection",
        )

    relay_model_id = str(model.get("id") or requested_model)
    if deepseek_search:
        url, key, api_config, upstream_model = await _resolve_native_relay_connection(
            request,
            relay_model_id,
            model=model,
            expected_protocol="openai-completions",
            label="DeepSeek native search",
        )
    else:
        url, key, api_config, upstream_model = await _anthropic_upstream(
            request, relay_model_id, model=model
        )
    payload = _anthropic_relay_payload(form_data, upstream_model)
    # Hash the exact provider payload, including the mapped model.  This is
    # only an idempotency fallback; New API request ids remain authoritative
    # whenever the provider returns one.
    request_hash = hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    beta_values = [
        value.strip()
        for value in request.headers.get("anthropic-beta", "").split(",")
        if value.strip()
    ]
    headers = _build_anthropic_headers(
        key,
        api_config,
        user=user,
        extra_beta=beta_values,
    )
    if request.headers.get("anthropic-version"):
        headers["anthropic-version"] = request.headers["anthropic-version"]
    headers["Accept-Encoding"] = "identity"

    session: aiohttp.ClientSession | None = None
    upstream: aiohttp.ClientResponse | None = None
    streaming = False
    try:
        session = await _get_relay_http_session()
        upstream = await _post_with_redirect(
            session,
            _native_resource_url(_normalize_anthropic_api_base(url), "messages"),
            json_data=payload,
            headers=headers,
        )
        response_headers = _relay_headers(upstream.headers)
        is_sse = "text/event-stream" in upstream.headers.get("Content-Type", "")
        provider_request_id = await _remember_relay_request(
            request, upstream, run=run, user=user, base_url=url, model_id=relay_model_id,
            api_path="/api/v1/agents/relay/messages", request_purpose=request_purpose,
        )
        if upstream.status < 400 and is_sse:
            streaming = True
            capture = _AnthropicSearchCapture(provider_request_id)

            return StreamingResponse(
                _native_relay_stream(
                    upstream,
                    capture,
                    run=run,
                    user=user,
                    request_hash=request_hash,
                    provider_request_id=provider_request_id,
                    billing_base_url=url,
                    model_id=relay_model_id,
                    api_path="/api/v1/agents/relay/messages",
                    request_purpose=request_purpose,
                ),
                status_code=upstream.status,
                headers=response_headers,
                media_type=None,
            )

        raw = await upstream.read()
        if upstream.status < 400:
            capture = _AnthropicUsageCapture()
            try:
                capture.capture_payload(json.loads(raw))
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            await _record_relay_usage(
                run=run,
                user_id=user.id,
                raw_usage=capture.usage,
                provider_response_id=capture.response_id,
                request_hash=request_hash,
                provider_request_id=_header_value(
                    upstream.headers, NEW_API_REQUEST_ID_HEADER
                ),
                billing_base_url=url,
                credit_user=user,
                credit_model_id=relay_model_id,
                credit_api_path="/api/v1/agents/relay/messages",
                request_purpose=request_purpose,
            )
        return Response(
            content=raw,
            status_code=upstream.status,
            headers=response_headers,
        )
    finally:
        if not streaming:
            if upstream is not None:
                upstream.close()


async def _responses_upstream(
    request: Request, run, *, model: dict | None = None
) -> tuple[str, str, dict, str]:
    model_id = str(run.model_id)
    if model is None:
        state_models = getattr(request.app.state, "MODELS", {}) or {}
        if hasattr(state_models, "get") and isinstance(
            state_models.get(model_id), dict
        ):
            model = state_models.get(model_id)
    return await _resolve_native_relay_connection(
        request,
        model_id,
        model=model,
        expected_protocol="openai-responses",
        label="OpenAI Responses",
    )


def _responses_relay_payload(form_data: dict, upstream_model: str) -> dict:
    """Return the DSH Responses request with only its provider model mapped.

    DSH's pi-ai adapter owns the Responses wire contract.  In particular it
    has already resolved reasoning capabilities and serialized the request
    fields accepted by the selected provider.  WangH must therefore not
    normalize, drop, or synthesize any field here; doing so would create a
    second provider adapter and could silently change the user's selected
    reasoning mode.  ``dict`` creates a new top-level object so replacing the
    alias cannot mutate the request object retained by the DSH runtime.
    """

    payload = dict(form_data)
    payload["model"] = upstream_model
    return payload


def _anthropic_relay_payload(form_data: dict, upstream_model: str) -> dict:
    """Return the DSH Anthropic Messages request with only model mapping.

    Anthropic Messages requests are emitted by DSH's native adapter.  Keep
    every top-level and nested field byte-for-byte equivalent (aside from the
    provider model alias), including ``thinking``, ``metadata``, tool blocks,
    and future protocol extensions that WangH does not understand yet.
    """

    payload = dict(form_data)
    payload["model"] = upstream_model
    return payload


class _RelayClientDisconnected(asyncio.CancelledError):
    """The relay's receive watcher confirmed that its HTTP client left."""


async def _relay_while_connected(request: Request, operation):
    """Cancel owned relay I/O on disconnect and join the receive watcher."""
    disconnected = False
    failure: BaseException | None = None
    result = None

    async with anyio.create_task_group() as tasks:
        async def watch_disconnect():
            nonlocal disconnected
            # FastAPI has already consumed the JSON request body. Waiting for
            # the next ASGI message observes disconnect without polling or a
            # deadline that would delay a healthy provider response.
            while True:
                message = await request.receive()
                if message["type"] == "http.disconnect":
                    disconnected = True
                    tasks.cancel_scope.cancel()
                    return

        tasks.start_soon(watch_disconnect)
        try:
            # Keep post/read in the calling task so a response cannot be lost
            # between a child task finishing and transferring its ownership.
            result = await operation()
        except BaseException as exc:
            # Re-raise outside the task group to preserve upstream exceptions
            # instead of wrapping them in an ExceptionGroup.
            failure = exc
        finally:
            tasks.cancel_scope.cancel()

    if disconnected and (failure is None or isinstance(failure, asyncio.CancelledError)):
        raise _RelayClientDisconnected
    if failure is not None:
        raise failure
    return result


async def _harness_openai_responses_relay(
    request: Request,
    form_data: dict,
    x_wanglab_agent_run_id: str | None,
    user,
    run_id: str | None = None,
    *,
    compact: bool = False,
):
    request_purpose = "compaction" if compact else _relay_request_purpose(request)
    resource = "responses/compact" if compact else "responses"
    api_path = f"/api/v1/agents/relay/{resource}"
    requested_model = form_data.get("model")
    run, model, direct = await _relay_run_and_model(
        request,
        user,
        requested_model=requested_model,
        run_header=_relay_run_identity(run_id, x_wanglab_agent_run_id),
    )
    if _relay_protocol(run) != "openai-responses":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Harness relay protocol does not match OpenAI Responses",
        )
    if direct:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Server-side Responses relay is unavailable for a browser-only connection",
        )

    relay_model_id = run.model_id
    url, key, api_config, upstream_model = await _responses_upstream(
        request, run, model=model
    )
    payload = _responses_relay_payload(form_data, upstream_model)
    # Keep billing dedupe tied to the bytes WangH actually sends upstream,
    # rather than to the DSH alias before model mapping.
    request_hash = hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()
    headers, cookies = await get_headers_and_cookies(
        request,
        url,
        key,
        api_config,
        request.state.metadata,
        user=user,
    )
    headers["Accept-Encoding"] = "identity"

    session: aiohttp.ClientSession | None = None
    upstream: aiohttp.ClientResponse | None = None
    streaming = False

    async def forward_response():
        nonlocal session, upstream
        session = await _get_relay_http_session()
        upstream = await session.post(
            _native_resource_url(_normalize_responses_base_url(url), resource),
            json=payload,
            headers=headers,
            cookies=cookies,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        )
        response_headers = _relay_headers(upstream.headers)
        is_sse = "text/event-stream" in upstream.headers.get("Content-Type", "")
        provider_request_id = await _remember_relay_request(
            request, upstream, run=run, user=user, base_url=url, model_id=relay_model_id,
            api_path=api_path, request_purpose=request_purpose,
        )
        if upstream.status < 400 and is_sse:
            capture = _ResponsesUsageCapture()

            return StreamingResponse(
                _native_relay_stream(
                    upstream,
                    capture,
                    run=run,
                    user=user,
                    request_hash=request_hash,
                    provider_request_id=provider_request_id,
                    billing_base_url=url,
                    model_id=relay_model_id,
                    api_path=api_path,
                    request_purpose=request_purpose,
                ),
                status_code=upstream.status,
                headers=response_headers,
                media_type=None,
            )

        raw = await upstream.read()
        if upstream.status < 400:
            capture = _ResponsesUsageCapture()
            try:
                capture.capture_payload(json.loads(raw))
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            await _record_relay_usage(
                run=run,
                user_id=user.id,
                raw_usage=capture.usage,
                provider_response_id=capture.response_id,
                request_hash=request_hash,
                provider_request_id=_header_value(
                    upstream.headers, NEW_API_REQUEST_ID_HEADER
                ),
                billing_base_url=url,
                credit_user=user,
                credit_model_id=relay_model_id,
                credit_api_path=api_path,
                request_purpose=request_purpose,
            )
        return Response(
            content=raw,
            status_code=upstream.status,
            headers=response_headers,
        )

    try:
        response = await _relay_while_connected(request, forward_response)
        # Transfer upstream ownership only after the disconnect watcher has
        # stopped; StreamingResponse will then own its ASGI receive channel.
        streaming = isinstance(response, StreamingResponse)
        return response
    except _RelayClientDisconnected:
        # A confirmed client disconnect still needs a non-success response at
        # the HTTP boundary: BaseHTTPMiddleware otherwise drops CancelledError
        # before response.start and reports "No response returned." External
        # task cancellation continues to propagate normally.
        return Response(status_code=499)
    except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, TimeoutError) as error:
        return JSONResponse(
            status_code=504 if isinstance(error, TimeoutError) else 502,
            content={"error": _responses_transport_error(error)},
        )
    finally:
        if not streaming:
            if upstream is not None:
                upstream.close()


@router.post("/relay/runs/{run_id}/v1/responses", include_in_schema=False)
@router.post("/relay/runs/{run_id}/responses", include_in_schema=False)
@router.post("/relay/v1/responses", include_in_schema=False)
@router.post("/relay/responses", include_in_schema=False)
async def harness_openai_responses_relay(
    request: Request,
    form_data: dict,
    x_wanglab_agent_run_id: str | None = Header(default=None),
    user=Depends(get_verified_user),
    *,
    run_id: str | None = None,
):
    return await _harness_openai_responses_relay(
        request,
        form_data,
        x_wanglab_agent_run_id,
        user,
        run_id=_relay_run_identity(run_id, x_wanglab_agent_run_id),
    )


@router.post("/relay/runs/{run_id}/v1/responses/compact", include_in_schema=False)
@router.post("/relay/runs/{run_id}/responses/compact", include_in_schema=False)
@router.post("/relay/v1/responses/compact", include_in_schema=False)
@router.post("/relay/responses/compact", include_in_schema=False)
async def harness_openai_compaction_relay(
    request: Request,
    form_data: dict,
    x_wanglab_agent_run_id: str | None = Header(default=None),
    user=Depends(get_verified_user),
    *,
    run_id: str | None = None,
):
    """Native compaction shares the same model authorization and billing as Responses."""
    return await _harness_openai_responses_relay(
        request, form_data, x_wanglab_agent_run_id, user,
        run_id=_relay_run_identity(run_id, x_wanglab_agent_run_id), compact=True,
    )


def _run_summary(run) -> dict:
    # config holds the internal worker URL and executor paths; lease_owner names
    # the server process. Neither belongs in a browser response.
    return run.model_dump(exclude={"config", "task_id", "user_id", "lease_owner"})


def _session_summary(session) -> dict:
    summary = session.model_dump(exclude={"context_state", "user_id"})
    context_state = (
        session.context_state if isinstance(session.context_state, dict) else {}
    )
    harness = context_state.get("harness")
    harness = harness if isinstance(harness, dict) else {}
    harness_summary = {
        "session_id": harness.get("session_id") or session.harness_session_id,
        "projections": (
            harness.get("projections")
            if isinstance(harness.get("projections"), dict)
            else {}
        ),
        "projection_seqs": (
            harness.get("projection_seqs")
            if isinstance(harness.get("projection_seqs"), dict)
            else {}
        ),
    }
    if isinstance(harness.get("subagents"), dict):
        harness_summary["subagents"] = harness["subagents"]
    summary["harness"] = harness_summary
    return summary


def _job_summary(job) -> dict:
    summary = job.model_dump(
        exclude={"request", "result", "resource_limits", "user_id"}
    )
    request = job.request if isinstance(job.request, dict) else {}
    result = job.result if isinstance(job.result, dict) else {}
    dsh_job = result.get("dsh_job") or request.get("dsh_job")
    if isinstance(dsh_job, dict):
        summary["dsh_job"] = dsh_job
    return summary


def _run_usage(run, *, user_id: str) -> dict:
    totals = Agents.usage_totals(run.id)
    completed = Agents.get_event_by_dedupe_key(
        run.id,
        "response:completed",
        user_id=user_id,
    )
    completed_data = (
        completed.data if completed and isinstance(completed.data, dict) else {}
    )
    final_usage = completed_data.get("usage")
    if not isinstance(final_usage, dict):
        return totals

    usage = {**totals, **final_usage}
    for key, total_value in totals.items():
        final_value = final_usage.get(key)
        if (
            isinstance(total_value, Number)
            and not isinstance(total_value, bool)
            and isinstance(final_value, Number)
            and not isinstance(final_value, bool)
        ):
            usage[key] = max(total_value, final_value)
    input_tokens = sum(
        max(0, int(usage.get(key) or 0))
        for key in (
            "uncached_input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
        )
    )
    output_tokens = max(0, int(usage.get("output_tokens") or 0))
    usage["input_tokens"] = max(
        input_tokens,
        int(usage.get("input_tokens") or 0),
    )
    usage["prompt_tokens"] = max(
        usage["input_tokens"],
        int(usage.get("prompt_tokens") or 0),
    )
    usage["completion_tokens"] = max(
        output_tokens,
        int(usage.get("completion_tokens") or 0),
    )
    if "total_tokens" in usage:
        usage["total_tokens"] = max(0, int(usage.get("total_tokens") or 0))
    usage["cache_hit_ratio"] = (
        max(0, int(usage.get("cache_read_tokens") or 0)) / input_tokens
        if input_tokens
        else 0.0
    )
    return usage


def _event_summary(event) -> dict:
    item = event.model_dump()
    data = event.data if isinstance(event.data, dict) else {}
    keys_by_type = {
        "request.snapshot": ("model",),
        "provider.completed": ("usage",),
        "provider.usage": ("usage",),
        "assistant.completed": ("usage",),
        "response.completed": ("usage", "finish_reason"),
        "prompt.accepted": ("rpc_id", "workspace_files"),
        "turn.started": ("turn",),
        "turn.completed": ("turn", "reason"),
        "context.compaction.started": (
            "compactionId",
            "sourceCommandId",
            "turn",
        ),
        "context.compaction.summary": (
            "compactionId",
            "sourceCommandId",
            "summary",
            "shadowedRange",
            "shadowedSeqs",
            "shadowedTokenCount",
            "provider",
            "model",
            "maxTokens",
            "usage",
        ),
        "context.compaction.pruned": (
            "shadowedRange",
            "shadowedSeqs",
            "shadowedTokenCount",
        ),
        "context.compaction.completed": (
            "compactionId",
            "sourceCommandId",
            "turn",
        ),
        "context.compaction.failed": (
            "compactionId",
            "sourceCommandId",
            "turn",
            "error",
        ),
        "command.started": ("commandId", "name", "args", "source"),
        "command.completed": (
            "commandId",
            "kind",
            "text",
            "sourceEventSeq",
        ),
        "command.failed": ("commandId", "kind", "text"),
        "tool.called": ("call_id", "name", "arguments"),
        "tool.completed": ("call_id", "result", "error"),
        "run.failed": ("error",),
        "run.interrupted": ("error",),
        "run.recovered": ("attempt_count",),
        "interaction.approval.requested": (
            "rpc_id",
            "kind",
            "status",
            "sessionId",
            "approvalId",
            "toolName",
            "callId",
            "reason",
        ),
        "interaction.question.requested": (
            "rpc_id",
            "kind",
            "status",
            "sessionId",
            "questions",
        ),
        "interaction.resolved": (
            "rpc_id",
            "kind",
            "status",
            "sessionId",
            "approvalId",
            "questionRpcId",
            "outcome",
        ),
    }
    summary = {
        key: data[key] for key in keys_by_type.get(event.type, ()) if key in data
    }
    if event.type == "request.snapshot":
        tools = data.get("tools")
        summary["tools_count"] = len(tools) if isinstance(tools, list) else 0
    item["data"] = summary
    return item


class ImageToolPreference(BaseModel):
    model: str | None = Field(default=None, max_length=256)
    resolution: str = Field(default="1K", max_length=8)


def _image_tool_settings(request: Request, user) -> dict:
    models = _image_tool_models(request, user)
    model, resolution = user_image_tool_preference(user)
    effective, _fallback_from = _image_tool_choice(models, model)
    if effective is not None:
        resolution = _clamp_image_resolution(resolution, _image_tool_resolutions(models[effective]))
    return {
        "model": model,
        "resolution": resolution,
        # A saved model the account can no longer use is reported, not hidden;
        # the tool falls back to the automatic default.
        "available": model in models if model else True,
        "default_model": _image_tool_choice(models, None)[0],
        "options": [
            {
                "id": model_id,
                "name": str(entry.get("name") or model_id),
                "resolutions": _image_tool_resolutions(entry),
            }
            for model_id, entry in models.items()
        ],
    }


@router.get("/image-tool-settings")
async def get_image_tool_settings(request: Request, user=Depends(get_verified_user)):
    """Return this account's image tool model, default resolution and choices."""
    return _image_tool_settings(request, user)


@router.put("/image-tool-settings")
async def update_image_tool_settings(
    request: Request, form: ImageToolPreference, user=Depends(get_verified_user)
):
    """Save the image tool model and resolution among this account's image models."""
    from open_webui.utils.image_generation import IMAGE_RESOLUTIONS

    models = _image_tool_models(request, user)
    if form.model is not None and form.model not in models:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image model is not available")
    if form.resolution not in IMAGE_RESOLUTIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image resolution must be 1K, 2K or 4K")
    effective, _fallback_from = _image_tool_choice(models, form.model)
    resolution = (
        _clamp_image_resolution(form.resolution, _image_tool_resolutions(models[effective]))
        if effective is not None else form.resolution
    )
    saved = await asyncio.to_thread(
        Users.update_wangh_image_tool_by_id, str(user.id), form.model, resolution
    )
    if saved is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return _image_tool_settings(request, saved)


class SubagentModelPreference(BaseModel):
    model: str | None = Field(default=None, max_length=64)
    reasoning_effort: str | None = Field(default=None, max_length=16)


def _subagent_model_settings(request: Request, user) -> dict:
    authorized = authorized_subagent_child_models(request, user)
    model, effort = user_subagent_preference(user)
    return {
        "model": model,
        "reasoning_effort": effort,
        # A saved choice the account can no longer use is reported, not hidden;
        # runs fall back to the first available option.
        "available": any(choice == model for choice, *_ in authorized) if model else True,
        "options": [
            {
                "id": choice,
                "name": str(entry.get("name") or choice),
                "reasoning_efforts": list(subagent_choice_efforts(choice)),
            }
            for choice, _model_id, entry in authorized
        ],
    }


@router.get("/subagent-model")
async def get_subagent_model(request: Request, user=Depends(get_verified_user)):
    """Return this account's default child model, thinking level and choices."""
    return _subagent_model_settings(request, user)


@router.put("/subagent-model")
async def update_subagent_model(
    request: Request, form: SubagentModelPreference, user=Depends(get_verified_user)
):
    """Save the default child model among this account's authorized choices."""
    effort = form.reasoning_effort or None
    if form.model is not None:
        if form.model not in {choice for choice, *_ in authorized_subagent_child_models(request, user)}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Subagent model is not available")
        if effort is not None and effort not in subagent_choice_efforts(form.model):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported thinking level for this model")
    elif effort is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a subagent model first")
    saved = await asyncio.to_thread(
        Users.update_wangh_subagent_model_by_id, str(user.id), form.model, effort
    )
    if saved is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return _subagent_model_settings(request, saved)


@router.get("/panel")
async def get_agent_panel(
    request: Request,
    chat_id: str,
    selected_run_id: str | None = None,
    event_after_seq: int = Query(default=-1, ge=-1),
    event_tail: bool = False,
    event_limit: int = Query(default=AGENT_EVENT_PAGE_SIZE, ge=1, le=500),
    run_limit: int = Query(default=12, ge=1, le=50),
    job_limit: int = Query(default=25, ge=1, le=100),
    user=Depends(get_verified_user),
):
    """Return the lightweight state needed by the polling Agent panel."""
    session = Agents.get_session_by_chat(chat_id, user.id)
    runs = Agents.list_runs(user.id, chat_id=chat_id, limit=run_limit)

    selected_run = None
    if selected_run_id:
        candidate = Agents.get_run(selected_run_id, user_id=user.id)
        if candidate is not None and candidate.chat_id == chat_id:
            selected_run = candidate
    if selected_run is None:
        latest_run_id = session.current_run_id if session else None
        selected_run = next(
            (run for run in runs if run.id == latest_run_id),
            runs[0] if runs else None,
        )

    jobs = (
        Agents.list_jobs(user.id, session_id=selected_run.session_id, limit=job_limit)
        if selected_run
        else []
    )
    usage = _run_usage(selected_run, user_id=user.id) if selected_run else None

    events = []
    has_more = False
    next_seq = event_after_seq
    if session:
        after_seq = (
            max(-1, session.last_event_seq - event_limit)
            if event_tail
            else event_after_seq
        )
        events, has_more = Agents.list_events(
            session.id,
            user_id=user.id,
            after_seq=after_seq,
            limit=event_limit,
        )
        next_seq = events[-1].seq if events else after_seq

    return {
        "runtime": await get_agent_runtime_status(
            getattr(request.app.state, "redis", None)
        ),
        "session": _session_summary(session) if session else None,
        "runs": [_run_summary(run) for run in runs],
        "selected_run": (
            {**_run_summary(selected_run), "usage": usage} if selected_run else None
        ),
        "jobs": [_job_summary(job) for job in jobs],
        "events": {
            "items": [_event_summary(event) for event in events],
            "next_seq": next_seq,
            "has_more": has_more,
        },
    }


@router.get("/projects", response_model=ProjectListResponse)
async def list_wanglab_projects(
    include_archived: bool = True,
    include_deleted: bool = False,
    user=Depends(get_verified_user),
):
    items = Projects.get_projects_by_user_id(
        user.id,
        include_archived=include_archived,
        include_deleted=include_deleted,
    )
    return ProjectListResponse(items=items, total=len(items))


@router.post("/projects", response_model=ProjectModel)
async def create_wanglab_project(
    form_data: ProjectForm,
    user=Depends(get_verified_user),
):
    name = form_data.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WanglabAI project name is required",
        )
    return Projects.create_project(user.id, form_data.model_copy(update={"name": name}))


@router.get("/projects/{project_id}", response_model=ProjectModel)
async def get_wanglab_project(project_id: int, user=Depends(get_verified_user)):
    project = Projects.get_project_by_id(project_id, user.id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return project


@router.get("/projects/{project_id}/chats", response_model=list[ChatResponse])
async def list_wanglab_project_chats(
    project_id: int,
    include_archived: bool = True,
    limit: int = Query(default=100, ge=1, le=500),
    user=Depends(get_verified_user),
):
    """List only the caller's chats bound to an active owned project."""
    project = Projects.get_project_by_id(project_id, user.id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    chats = Chats.get_chat_list_by_user_id(
        user.id,
        include_archived=include_archived,
        filter={"project_id": project_id},
        limit=limit,
    )
    return [ChatResponse(**chat.model_dump()) for chat in chats]


@router.put("/projects/{project_id}", response_model=ProjectModel)
async def update_wanglab_project(
    project_id: int,
    form_data: ProjectUpdateForm,
    user=Depends(get_verified_user),
):
    if form_data.name is not None and not form_data.name.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WanglabAI project name is required",
        )
    payload = form_data
    if form_data.name is not None:
        payload = form_data.model_copy(update={"name": form_data.name.strip()})
    project = Projects.update_project_by_id(project_id, user.id, payload)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return project


@router.delete("/projects/{project_id}", response_model=bool)
async def delete_wanglab_project(project_id: int, user=Depends(get_verified_user)):
    deleted = Projects.delete_project_by_id(project_id, user.id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return True


@router.post("/projects/{project_id}/archive", response_model=ProjectModel)
async def archive_wanglab_project(project_id: int, user=Depends(get_verified_user)):
    project = Projects.archive_project_by_id(project_id, user.id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return project


@router.post("/projects/{project_id}/restore", response_model=ProjectModel)
async def restore_wanglab_project(project_id: int, user=Depends(get_verified_user)):
    project = Projects.restore_project_by_id(project_id, user.id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return project


@router.get("/")
async def list_agent_runs(
    chat_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    user=Depends(get_verified_user),
):
    return {"items": [_run_summary(run) for run in Agents.list_runs(user.id, chat_id=chat_id, limit=limit)]}


@router.get("/runs/{run_id}")
async def get_agent_run(run_id: str, user=Depends(get_verified_user)):
    run = Agents.get_run(run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return {**_run_summary(run), "usage": _run_usage(run, user_id=user.id)}


@router.get("/runs/{run_id}/jobs")
async def get_agent_jobs(
    request: Request,
    run_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    user=Depends(get_verified_user),
):
    run = Agents.get_run(run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    try:
        await reconcile_finished_harness_jobs(request=request, user=user, run=run)
    except (HarnessRuntimeError, TimeoutError) as error:
        log.warning("Could not synchronize Harness jobs for run %s: %s", run.id, error)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="Harness job history is unavailable",
        ) from error
    jobs = Agents.list_jobs(user.id, session_id=run.session_id, limit=limit)
    return {"items": [_job_summary(job) for job in jobs]}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    request: Request,
    run_id: str,
    user=Depends(get_verified_user),
):
    run = Agents.request_cancel(run_id=run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    await cancel_agent_run(getattr(request.app.state, "redis", None), run)
    return run


@router.post("/runs/{run_id}/interactions/{rpc_id}/respond")
async def respond_to_agent_interaction(
    request: Request,
    run_id: str,
    rpc_id: str,
    form_data: HarnessInteractionResponseForm,
    user=Depends(get_verified_user),
):
    run = Agents.get_run(run_id, user_id=user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    try:
        return await respond_harness_interaction(
            request=request,
            user=user,
            run=run,
            rpc_id=rpc_id,
            value=form_data.value,
        )
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error


@router.get("/chats/{chat_id}/session")
async def get_agent_session(chat_id: str, user=Depends(get_verified_user)):
    session = Agents.get_session_by_chat(chat_id, user.id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return _session_summary(session)


@router.get("/sessions/{session_id}/events")
async def get_agent_events(
    session_id: str,
    after_seq: int = Query(default=-1, ge=-1),
    limit: int = Query(default=AGENT_EVENT_PAGE_SIZE, ge=1, le=500),
    summary: bool = False,
    user=Depends(get_verified_user),
):
    items, has_more = Agents.list_events(
        session_id,
        user_id=user.id,
        after_seq=after_seq,
        limit=limit,
    )
    return {
        "items": [_event_summary(item) for item in items] if summary else items,
        "next_seq": items[-1].seq if items else after_seq,
        "has_more": has_more,
    }
