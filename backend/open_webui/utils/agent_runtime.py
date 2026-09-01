import base64
import copy
import hashlib
import hmac
import json
import logging
import time
import uuid
import zlib
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken

from open_webui.env import (
    AGENT_DEFAULT_TERMINAL_ID,
    AGENT_QUEUE_PREFIX,
    AGENT_RESOURCE_POOL_ID,
    AGENT_RUNTIME_SECRET,
    AGENT_TERMINAL_POLICY_ID,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
    AGENT_WORKSPACE_QUOTA_BYTES,
    WEBUI_SECRET_KEY,
)
from open_webui.models.agents import Agents, AgentJobModel, AgentRunModel
from open_webui.models.chats import Chats
from open_webui.utils.agent_workspace import (
    conversation_workspace_path,
    workspace_key,
    workspace_limits,
)
from open_webui.utils.harness_pool import (
    assigned_harness_worker,
    select_harness_worker,
)
from open_webui.utils.response import merge_usage, normalize_usage
from open_webui.utils.dsh_presets import (
    requested_dsh_agent_preset,
)

log = logging.getLogger(__name__)

_RESUME_CURSOR_UNSET = object()
_API_INTERNAL_FORM_FIELDS = frozenset(
    {
        # WangH admission fields are persisted in the outer metadata object,
        # not replayed as provider request fields.
        "metadata",
        "chat_id",
        "id",
        "parent_id",
        "parent_message",
        "session_id",
        "model_item",
        "background_tasks",
    }
)

AGENT_QUEUE_KEY = f"{AGENT_QUEUE_PREFIX}:queue"
AGENT_CANCEL_CHANNEL = f"{AGENT_QUEUE_PREFIX}:cancel"
AGENT_WAKE_CHANNEL = f"{AGENT_QUEUE_PREFIX}:wake"
AGENT_RUNTIME_STATUS_KEY = (
    f"{AGENT_QUEUE_PREFIX}:resource-pool:{AGENT_RESOURCE_POOL_ID}:status"
)
PUBLIC_API_COMPAT_PATHS = frozenset(
    {
        "/api/v1/chat/completions",
        "/api/v1/messages",
        "/api/message",
        "/api/v1/responses",
    }
)
_MANAGED_DSH_PROVIDER_PREFIX = "wanglab-model-"

_DSH_SEARCH_FAMILY_ALIASES = {
    "anthropic": "anthropic",
    "claude": "anthropic",
    "deepseek": "deepseek",
    "deepseek-ai": "deepseek",
    "deepseek-official": "deepseek",
    "google": "google",
    "gemini": "google",
    "openai": "openai",
    "chatgpt": "openai",
    "gpt": "openai",
    "xai": "xai",
    "grok": "xai",
}


def is_public_api_compat_path(path: Any) -> bool:
    """Return whether *path* uses the legacy public API compatibility shim.

    The WangH browser/DSH surface deliberately uses a different route and
    never receives this projection.  Keeping the predicate in one place
    prevents a new API alias from accidentally enabling the shim for native
    web conversations.
    """

    return str(path or "") in PUBLIC_API_COMPAT_PATHS


def managed_dsh_provider_name(model_id: str) -> str:
    """Return the durable DSH route used by one managed OpenWebUI model."""

    digest = hashlib.sha256(str(model_id).encode("utf-8")).hexdigest()[:24]
    return f"{_MANAGED_DSH_PROVIDER_PREFIX}{digest}"


def _runtime_status_fallback() -> dict:
    limits = workspace_limits()
    user_memory = max(1, int(limits["memory_bytes"]))
    shared_memory = max(user_memory, int(limits["shared_memory_bytes"]))
    return {
        "state": "unavailable",
        "active_workspaces": 0,
        "active_runs": 0,
        "queued": 0,
        "delayed": 0,
        "resource_waiting": 0,
        "waiting": 0,
        "capacity": max(1, shared_memory // user_memory),
        "cpu_demand_ratio": 0.0,
        "memory_reservation_ratio": 0.0,
        "shared_cpu_cores": limits["shared_cpu_cores"],
        "shared_memory_bytes": shared_memory,
        "user_cpu_limit": limits["cpu_cores"],
        "user_memory_limit_bytes": user_memory,
        "updated_at": None,
    }


async def get_agent_runtime_status(redis) -> dict:
    fallback = _runtime_status_fallback()
    if redis is None:
        return fallback
    try:
        raw = await redis.get(AGENT_RUNTIME_STATUS_KEY)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        value = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(value, dict):
            return fallback
        updated_at = int(value.get("updated_at") or 0)
        if updated_at <= 0 or int(time.time() * 1000) - updated_at > 15_000:
            return fallback
        result = {
            **fallback,
            **{key: value[key] for key in fallback if key in value},
        }
        result["state"] = (
            str(result["state"])
            if result["state"] in {"idle", "available", "busy", "congested"}
            else "unavailable"
        )
        for key in (
            "active_workspaces",
            "active_runs",
            "queued",
            "delayed",
            "resource_waiting",
            "waiting",
            "capacity",
        ):
            result[key] = max(0, int(result[key] or 0))
        result["capacity"] = max(1, result["capacity"])
        for key in (
            "cpu_demand_ratio",
            "memory_reservation_ratio",
            "shared_cpu_cores",
            "user_cpu_limit",
        ):
            result[key] = max(0.0, float(result[key] or 0))
        for key in ("shared_memory_bytes", "user_memory_limit_bytes"):
            result[key] = max(0, int(result[key] or 0))
        result["updated_at"] = updated_at
        return result
    except (TypeError, ValueError, OverflowError, json.JSONDecodeError):
        return fallback
    except Exception:
        log.debug("Unable to read Agent runtime status", exc_info=True)
        return fallback


def is_image_model(model: Optional[dict]) -> bool:
    """Return whether a model is an image-generation-only model.

    ``image_generation`` is a capability that a conversational model may
    expose (for example, a model that can answer text and create an image in
    the same session).  It must not opt that model out of the DSH conversation
    runtime.  Only the explicit model-type marker or the canonical
    ``is_image_model`` flag selects the legacy image endpoint.
    """
    model = model or {}
    meta = (model.get("info") or {}).get("meta") or {}
    capabilities = meta.get("capabilities") or {}
    explicit_flag = capabilities.get("is_image_model")
    if explicit_flag is None:
        explicit_flag = meta.get("is_image_model", model.get("is_image_model"))
    return bool(
        explicit_flag is True
        or str(model.get("type") or "").lower() in {"image", "image_generation"}
    )


class UnsupportedModelProtocol(ValueError):
    """Raised when a catalog model cannot be represented by a DSH adapter.

    A conversational model must have one of the DSH-native wire contracts.
    Treating an unknown explicit provider type as OpenAI-compatible makes the
    request look valid until it reaches a different provider endpoint, where
    it can lose provider-specific tools, cache controls, or accounting data.
    """

    def __init__(self, protocol: object):
        value = str(protocol or "").strip() or "(empty)"
        self.protocol = value
        super().__init__(
            f"Model protocol '{value}' is not supported by the WangH DSH runtime"
        )


DSH_NATIVE_PROTOCOLS = frozenset(
    {
        "openai-completions",
        "openai-responses",
        "anthropic-messages",
        "google-generative-ai",
    }
)

_DSH_PROTOCOL_ALIASES = {
    # OpenAI-compatible Chat Completions
    "": "openai-completions",
    "openai": "openai-completions",
    "chat": "openai-completions",
    "chat-completions": "openai-completions",
    "openai-chat": "openai-completions",
    "openai-compatible": "openai-completions",
    "openai-compat": "openai-completions",
    # OpenAI Responses
    "response": "openai-responses",
    "responses": "openai-responses",
    "openai-response": "openai-responses",
    # Anthropic Messages
    "anthropic": "anthropic-messages",
    "messages": "anthropic-messages",
    "anthropic-message": "anthropic-messages",
    # Gemini contents/parts
    "gemini": "google-generative-ai",
    "google": "google-generative-ai",
    "google-generative": "google-generative-ai",
    "gemini-content": "google-generative-ai",
    "gemini-contents": "google-generative-ai",
}


def normalize_dsh_protocol(protocol: object) -> str:
    """Normalize one stored/provider protocol to a native DSH protocol.

    This helper is intentionally usable by durable run recovery as well as
    the model catalog.  Blank values retain the historical OpenAI-compatible
    default; any nonblank value needs an explicit DSH adapter mapping.
    """

    value = str(protocol or "").strip().lower().replace("_", "-")
    if value in DSH_NATIVE_PROTOCOLS:
        return value
    if value in _DSH_PROTOCOL_ALIASES:
        return _DSH_PROTOCOL_ALIASES[value]
    raise UnsupportedModelProtocol(protocol)


def protocol_for_model(model: Optional[dict]) -> str:
    """Resolve the DSH wire protocol advertised by a model row.

    Model rows have historically used OpenWebUI's short ``api_type`` names,
    while DSH settings use the exact pi-ai protocol identifiers.  Keep that
    compatibility at the catalog boundary only.  Once a run is created its
    protocol is one of the native DSH names and the relay can forward the
    adapter-produced request without rebuilding provider messages, tools,
    cache controls, or reasoning fields.
    """

    model = model if isinstance(model, dict) else {}
    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
    openai = model.get("openai") if isinstance(model.get("openai"), dict) else {}

    explicit_protocol = (
        model.get("protocol")
        or model.get("api")
        or openai.get("protocol")
        or openai.get("api")
        or meta.get("protocol")
        or meta.get("api")
    )
    if explicit_protocol:
        return normalize_dsh_protocol(explicit_protocol)

    # DSH's installed DeepSeek catalog adapter speaks OpenAI-compatible Chat
    # Completions. A legacy OpenWebUI connection may group DeepSeek and Claude
    # behind one New API URL and therefore carry ``api_type=anthropic`` at the
    # connection level. The explicit model family still selects the model
    # adapter; it must not turn a DeepSeek conversation into Claude Messages.
    provider_values = (
        model.get("catalogProvider"),
        model.get("catalog_provider"),
        model.get("provider_family"),
        openai.get("catalogProvider"),
        openai.get("provider_family"),
        meta.get("catalogProvider"),
        meta.get("provider_family"),
    )
    normalized_providers = {
        str(value or "").strip().lower().replace("_", "-")
        for value in provider_values
        if str(value or "").strip()
    }
    if normalized_providers.intersection({"deepseek", "deepseek-official"}):
        return "openai-completions"

    # ``api_type`` is copied from the exact enabled OpenWebUI connection at the
    # catalog boundary. Model/provider names are presentation and catalog
    # identity only; they must never silently change the configured wire.
    raw = model.get("api_type") or openai.get("api_type") or meta.get("api_type") or ""
    return normalize_dsh_protocol(raw)


def provider_family_for_model(
    model: Optional[dict], protocol: str | None = None
) -> str:
    """Return the explicit provider family used by DSH hosted tools.

    Family is catalog metadata, not a display-name guess.  When an older row
    has no family declaration, the native protocol supplies only the neutral
    OpenAI/Anthropic/Google family that DSH can prove from its wire contract.
    """

    model = model if isinstance(model, dict) else {}
    info = model.get("info") if isinstance(model.get("info"), dict) else {}
    meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
    openai = model.get("openai") if isinstance(model.get("openai"), dict) else {}
    for source in (model, openai, info, meta):
        for key in (
            "catalogProvider",
            "catalog_provider",
            "provider_family",
            "providerFamily",
            "family",
        ):
            value = str(source.get(key) or "").strip().lower().replace("_", "-")
            if not value:
                continue
            return _DSH_SEARCH_FAMILY_ALIASES.get(value, value)

    native_protocol = protocol or protocol_for_model(model)
    return {
        "anthropic-messages": "anthropic",
        "google-generative-ai": "google",
        "openai-responses": "openai",
        "openai-completions": "openai",
    }.get(native_protocol, "")


def dsh_search_route_claims(run: Any, model: Optional[dict]) -> dict[str, Any]:
    """Build the signed route claims consumed by DSH's hosted search plugin."""

    protocol = normalize_dsh_protocol(getattr(run, "protocol", None))
    family = provider_family_for_model(model, protocol)
    model_id = str(getattr(run, "model_id", "") or "").strip()
    uses_run_model = (
        (protocol == "anthropic-messages" and family == "anthropic")
        or (protocol == "openai-responses" and family in {"openai", "xai"})
        or (protocol == "google-generative-ai" and family == "google")
    )
    return {
        "search_protocol": protocol,
        "search_model_id": model_id,
        "search_family": family,
        "search_uses_run_model": uses_run_model,
    }


def should_use_agent_runtime(
    *, model: Optional[dict], chat_id: Optional[str], message_id: Optional[str]
) -> bool:
    # WangH/DSH owns every conversational execution path, including vision and
    # tool-capable models. Image generation remains a distinct product flow and
    # must keep using the established images/image_generation route.
    del chat_id, message_id
    return not is_image_model(model)


def _json_value(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return str(value)


def _canonical_tool_arguments(arguments: Any) -> str:
    if isinstance(arguments, str):
        try:
            value = json.loads(arguments)
        except (json.JSONDecodeError, TypeError):
            value = arguments.strip()
    else:
        value = arguments
    return json.dumps(
        _json_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def stable_tool_call_id(
    metadata: dict,
    *,
    name: str,
    call_id: Optional[str],
    arguments: Any,
    call_index: int,
) -> str:
    """Return the provider ID or a deterministic replacement for missing IDs."""
    if call_id:
        return str(call_id)
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    canonical_arguments = _canonical_tool_arguments(arguments)
    digest = hashlib.sha256(
        f"{turn}:{step}:{call_index}:{name}:{canonical_arguments}".encode("utf-8")
    ).hexdigest()
    return f"call_{digest[:24]}"


def tool_idempotency_key(metadata: dict, *, call_id: str, call_index: int) -> str:
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    return f"tool:{turn}:{step}:{max(0, int(call_index))}:{call_id}"


def _agent_usage(metadata: dict) -> dict:
    usage = metadata.get("_agent_cumulative_usage")
    if isinstance(usage, dict):
        return normalize_usage(usage)
    run_id = metadata.get("agent_run_id")
    usage = Agents.usage_totals(run_id) if run_id else {}
    normalized = normalize_usage(usage)
    metadata["_agent_cumulative_usage"] = normalized
    return normalized


def _replay_state_with_usage(replay_state: Any, cumulative_usage: dict) -> Any:
    if replay_state is None:
        return None
    if isinstance(replay_state, dict):
        state = copy.deepcopy(replay_state)
        state["cumulative_usage"] = copy.deepcopy(cumulative_usage)
        return state
    return {
        "response": _json_value(replay_state),
        "cumulative_usage": copy.deepcopy(cumulative_usage),
    }


def _secret_bytes() -> bytes:
    secret = AGENT_RUNTIME_SECRET or WEBUI_SECRET_KEY or "wanglab-agent-runtime-local"
    return str(secret).encode("utf-8")


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(_secret_bytes()).digest())
    return Fernet(key)


def encrypt_json(value: Any) -> str:
    payload = json.dumps(
        _json_value(value), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    compressed = zlib.compress(payload, level=6)
    encoded = b"Z1" + compressed if len(compressed) < len(payload) else b"J1" + payload
    return _fernet().encrypt(encoded).decode("ascii")


def decrypt_json(token: str) -> Any:
    try:
        payload = _fernet().decrypt(token.encode("ascii"))
    except (InvalidToken, ValueError, TypeError) as error:
        raise ValueError("Invalid agent runtime payload") from error
    if payload.startswith(b"Z1"):
        try:
            payload = zlib.decompress(payload[2:])
        except zlib.error as error:
            raise ValueError("Invalid compressed agent runtime payload") from error
    elif payload.startswith(b"J1"):
        payload = payload[2:]
    # Tokens written before compression support contain raw JSON.
    return json.loads(payload.decode("utf-8"))


def internal_runtime_token() -> str:
    return hmac.new(
        _secret_bytes(), b"wanglab-agent-runtime-v1", hashlib.sha256
    ).hexdigest()


def verify_internal_runtime_token(token: str) -> bool:
    return hmac.compare_digest(str(token or ""), internal_runtime_token())


def agent_lease_kwargs(metadata: dict) -> dict:
    owner = metadata.get("agent_lease_owner")
    generation = metadata.get("agent_lease_generation")
    if owner and generation is not None:
        return {
            "lease_owner": str(owner),
            "lease_generation": int(generation),
        }
    return {}


def _minimal_workspace_reference(value: Any) -> Optional[dict]:
    if not isinstance(value, dict) or value.get("type") != "workspace_file":
        return None
    path = value.get("path")
    if not isinstance(path, str) or not path:
        return None
    reference = {"type": "workspace_file", "path": path}
    for key in ("name", "status", "content_type"):
        item = value.get(key)
        if isinstance(item, str) and item:
            reference[key] = item
    return reference


def _minimal_message_content(value: Any) -> Any:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""

    content: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in {"text", "input_text"} and isinstance(item.get("text"), str):
            content.append({"type": item_type, "text": item["text"]})
            continue
        reference = _minimal_workspace_reference(item)
        if reference:
            content.append(reference)
            continue
        if item_type in {"image_url", "input_image", "image"}:
            image = {
                key: copy.deepcopy(item[key])
                for key in (
                    "type",
                    "image_url",
                    "image",
                    "source",
                    "media_type",
                    "mediaType",
                    "data",
                    "name",
                    "filename",
                )
                if key in item
            }
            if image:
                content.append(image)
    return content


def _minimal_api_messages(form_data: dict) -> list[dict]:
    """Copy API messages without imposing OpenWebUI's message vocabulary.

    This function is used only by the public API compatibility shim.  DSH's
    browser surface sends a structured ``session.prompt`` message and never
    goes through this serializer.  Provider adapters can add new roles,
    content blocks, tool-call metadata, signatures, or cache annotations, so
    filtering the message down to a hand-written subset would make an API
    request non-replayable.  Keep every JSON value intact and let the shim's
    later text projection decide what it can present to ``session.prompt``.
    """

    return [
        _json_value(value)
        for value in (form_data.get("messages") or [])
        if isinstance(value, dict)
    ]


def _minimal_current_message(form_data: dict, metadata: dict) -> dict:
    message = metadata.get("parent_message")
    if not isinstance(message, dict) or message.get("role") not in {None, "user"}:
        message = next(
            (
                item
                for item in reversed(form_data.get("messages") or [])
                if isinstance(item, dict) and item.get("role") == "user"
            ),
            {},
        )

    current = {
        "role": "user",
        "content": _minimal_message_content(message.get("content")),
    }
    if isinstance(message.get("id"), str) and message["id"]:
        current["id"] = message["id"]
    files = [
        reference
        for item in (message.get("files") or [])
        if (reference := _minimal_workspace_reference(item)) is not None
    ]
    if files:
        current["files"] = files
    return current


def _harness_message_checkpoint(message: Any) -> Optional[dict]:
    if not isinstance(message, dict):
        return None
    checkpoint = message.get("harness")
    if not isinstance(checkpoint, dict):
        return None
    session_id = checkpoint.get("session_id")
    try:
        turn_end_seq = int(checkpoint.get("turn_end_seq"))
    except (TypeError, ValueError):
        return None
    if not isinstance(session_id, str) or not session_id or turn_end_seq < 0:
        return None
    return {"session_id": session_id, "turn_end_seq": turn_end_seq}


def _harness_session_plan(
    *,
    user_id: str,
    chat_id: Optional[str],
    message_id: Optional[str],
    context_state: Any,
    parent_response: Any,
    has_parent_response: bool,
    force_continue: bool = False,
) -> dict:
    harness_state = (
        context_state.get("harness") if isinstance(context_state, dict) else None
    )
    harness_state = harness_state if isinstance(harness_state, dict) else {}
    active_session_id = harness_state.get("session_id")
    active_session_id = (
        active_session_id
        if isinstance(active_session_id, str) and active_session_id
        else None
    )
    try:
        active_turn_end_seq = int(harness_state.get("turn_end_seq"))
    except (TypeError, ValueError):
        active_turn_end_seq = None

    # Native DSH prompts already carry the durable chat/session identity.  The
    # OpenWebUI history JSON is only a sidebar projection and must never decide
    # whether a DSH turn continues or forks.  Branch/fork decisions for this
    # surface are made by DSH's own session protocol.
    if force_continue and active_session_id:
        return {"mode": "continue", "session_id": active_session_id}

    parent_checkpoint = _harness_message_checkpoint(parent_response)
    if parent_checkpoint:
        if (
            active_session_id == parent_checkpoint["session_id"]
            and active_turn_end_seq == parent_checkpoint["turn_end_seq"]
        ):
            return {"mode": "continue", "session_id": active_session_id}
        return {
            "mode": "fork",
            "source_session_id": parent_checkpoint["session_id"],
            "at_seq": parent_checkpoint["turn_end_seq"],
        }

    # Chats created before Harness lineage markers can still continue their
    # current DSH session. A copied legacy chat starts a fresh session.
    if has_parent_response and active_session_id:
        return {"mode": "continue", "session_id": active_session_id}

    if active_session_id:
        empty_session_id = f"session-{uuid.uuid5(uuid.NAMESPACE_URL, f'{user_id}:{chat_id}:{message_id}')}"
        return {"mode": "new", "session_id": empty_session_id}
    return {"mode": "new", "session_id": chat_id}


def _previous_response_id(form_data: dict) -> Optional[str]:
    """Read the Responses protocol's durable parent response identity."""
    options = form_data.get("responses_options")
    if not isinstance(options, dict):
        return None
    value = options.get("previous_response_id")
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _parent_response(
    chat_id: Optional[str], metadata: dict
) -> tuple[Optional[dict], bool]:
    if not chat_id:
        return None, False
    current_message = metadata.get("parent_message")
    if not isinstance(current_message, dict):
        return None, False
    parent_id = current_message.get("parentId")
    if not isinstance(parent_id, str) or not parent_id:
        return None, False
    message = Chats.get_message_by_id_and_message_id(chat_id, parent_id)
    return (message if isinstance(message, dict) else None), True


def _minimal_agent_payload(
    *,
    model_id: str,
    form_data: dict,
    metadata: dict,
    api_request: bool,
) -> dict:
    current_message = _minimal_current_message(form_data, metadata)
    if api_request:
        # Public API callers are the compatibility boundary for which DSH's
        # ``session.prompt`` cannot accept an arbitrary role/history envelope.
        # Keep the encrypted request snapshot lossless here: DSH may add new
        # message roles, content blocks, tool fields, cache controls, or
        # reasoning metadata without requiring a WangH serializer update.
        # Identity/control fields are already represented in ``metadata`` and
        # must not be replayed as provider fields.
        minimal_form = {
            key: _json_value(value)
            for key, value in form_data.items()
            if key not in _API_INTERNAL_FORM_FIELDS
        }
        minimal_form["model"] = model_id
        minimal_form["messages"] = _minimal_api_messages(form_data)
        provider_metadata = metadata.get("provider_metadata")
        if provider_metadata is None:
            candidate = form_data.get("metadata")
            # ``chat_completion`` installs its internal metadata object on the
            # same form dict.  A separately supplied metadata object is a
            # provider field and should survive the snapshot.
            if candidate is not None and candidate is not metadata:
                provider_metadata = candidate
        if provider_metadata is not None:
            minimal_form["metadata"] = _json_value(provider_metadata)
    else:
        native_prompt = form_data.get("dsh_prompt")
        if metadata.get("dsh_native") is True and isinstance(native_prompt, dict):
            # Browser conversations already speak DSH's session.prompt wire
            # contract. Keep that payload intact across the encrypted queue so
            # the worker never has to rebuild it from an OpenWebUI message.
            minimal_form = {
                "model": model_id,
                "dsh_prompt": _json_value(native_prompt),
            }
        else:
            minimal_form = {
                "model": model_id,
                "messages": [current_message],
            }
    # These are provider-neutral request controls owned by DSH.  The old
    # OpenWebUI projection dropped ``tools`` while building the encrypted run
    # payload, which made external Responses/Chat callers appear tool-capable
    # at the HTTP boundary but left the Harness with no definitions to call.
    # Keep the structured values losslessly so the DSH protocol adapter can
    # decide how to execute them; never infer or synthesize tool semantics in
    # this control-plane serializer.
    for key in (
        "tools",
        "tool_ids",
        "files",
        "tool_choice",
        "temperature",
        "top_p",
        "max_tokens",
        "response_format",
        "stream_options",
        "responses_options",
    ):
        if key in form_data and form_data[key] is not None:
            minimal_form[key] = _json_value(form_data[key])
    # Browser conversations select reasoning through DSH's session model
    # directory. Only the public compatibility API may carry its own request
    # effort because it has no browser DSH selection surface.
    if api_request:
        reasoning_effort = form_data.get("reasoning_effort") or (
            form_data.get("params") or {}
        ).get("reasoning_effort")
        if isinstance(reasoning_effort, str) and reasoning_effort:
            minimal_form["params"] = {"reasoning_effort": reasoning_effort}

    minimal_metadata = {
        key: metadata.get(key)
        for key in (
            "user_id",
            "chat_id",
            "message_id",
            "parent_message_id",
            "session_id",
            # These fields are part of the WangH/DSH admission contract.  In
            # particular, ``dsh_native`` prevents the worker from projecting
            # DSH's authoritative transcript into the legacy OpenWebUI JSON
            # history, while the session/project identity keeps a fork bound
            # to the same tenant and workspace.
            "harness_session_id",
            "project_id",
            "terminal_id",
            "agent_preset",
            "dsh_native",
            "direct",
            "provider_metadata",
        )
        if metadata.get(key) is not None
    }
    if metadata.get("dsh_native") is not True:
        minimal_metadata["parent_message"] = current_message
    minimal_metadata["api_request"] = api_request

    return {
        "version": 1,
        "form_data": minimal_form,
        "metadata": minimal_metadata,
        "model_id": model_id,
    }


def prepare_agent_run(
    *,
    user_id: str,
    chat_id: Optional[str],
    message_id: Optional[str],
    model_id: str,
    model: dict,
    form_data: dict,
    metadata: dict,
    api_request: bool = False,
) -> tuple[AgentRunModel, bool]:
    requested_agent_preset = requested_dsh_agent_preset(form_data, metadata)
    # Fail before allocating a workspace/session.  An explicit unsupported
    # provider must be fixed in the model catalog, not admitted into a run
    # that later falls back to a different wire protocol.
    protocol = protocol_for_model(model)
    resolved_chat_id = None if api_request else chat_id
    resolved_message_id = message_id or f"chatcmpl-{uuid.uuid4().hex}"
    previous_run: Optional[AgentRunModel] = None
    if api_request:
        previous_id = _previous_response_id(form_data)
        if previous_id is not None:
            previous_run = Agents.get_run_by_message_id(
                previous_id,
                user_id=user_id,
            )
            if previous_run is None:
                raise ValueError(
                    "previous_response_id does not identify a response owned by this user"
                )

    # Responses requests normally receive an isolated API session.  A valid
    # previous_response_id is the explicit exception: bind the new turn to the
    # exact DSH session recorded by the previous run, including a session that
    # was rebound after a fork or a retry.
    requested_harness_session_id = metadata.get("harness_session_id")
    requested_harness_session_id = (
        str(requested_harness_session_id).strip()
        if isinstance(requested_harness_session_id, str)
        else ""
    )
    # Native DSH forks/descendants keep the WangH chat as their billing and
    # sidebar owner, but use a distinct durable AgentSession keyed by the DSH
    # session id.  Legacy/OpenWebUI requests retain the chat-id binding.
    harness_session_id = (
        requested_harness_session_id
        if requested_harness_session_id
        else (
            previous_run.harness_session_id
            if previous_run is not None
            else (
                str(resolved_chat_id) if resolved_chat_id else f"api-{uuid.uuid4().hex}"
            )
        )
    )
    requested_worker = metadata.get("harness_worker_url")
    requested_worker = (
        str(requested_worker).strip().rstrip("/")
        if isinstance(requested_worker, str) and requested_worker.strip()
        else None
    )
    harness_affinity_key = str(
        metadata.get("harness_affinity_key") or harness_session_id
    )
    harness_worker_url = select_harness_worker(
        harness_affinity_key,
        assigned_worker=requested_worker,
    )
    # A browser draft already owns an AgentSession keyed by its native DSH id,
    # but deliberately has no OpenWebUI chat row yet.  Looking it up by the
    # route-shaped chat id would try to insert a second session and collide on
    # the unique harness-session key before the first prompt can materialize
    # the chat.  Keep using the native key until draft admission binds it.
    unmaterialized_dsh_draft = (
        metadata.get("dsh_native") is True
        and metadata.get("dsh_unmaterialized_draft") is True
    )
    session_chat_id = (
        None
        if unmaterialized_dsh_draft
        or (
            requested_harness_session_id
            and resolved_chat_id
            and requested_harness_session_id != str(resolved_chat_id)
        )
        else resolved_chat_id
    )
    workspace_id = workspace_key(user_id)
    workspace = Agents.get_or_create_workspace(
        workspace_id=workspace_id,
        user_id=user_id,
        terminal_id=metadata.get("terminal_id") or AGENT_DEFAULT_TERMINAL_ID or None,
        policy_id=AGENT_TERMINAL_POLICY_ID,
        project_id=metadata.get("project_id"),
        quota_bytes=AGENT_WORKSPACE_QUOTA_BYTES,
        cpu_limit=str(AGENT_USER_CPU_CORES),
        memory_limit=str(AGENT_USER_MEMORY_BYTES),
    )
    agent_session = Agents.get_or_create_session(
        user_id=user_id,
        chat_id=session_chat_id,
        harness_session_id=harness_session_id,
        model_id=model_id,
        protocol=protocol,
        workspace_id=workspace.id,
        project_id=metadata.get("project_id"),
        harness_worker_url=harness_worker_url,
        # No WangH default exists.  An omitted preset is deliberate: DSH's
        # native roster/session.create chooses its own default.
        agent_preset=requested_agent_preset,
        agent_mode=(str(metadata.get("agent_mode") or "").strip() or None),
    )
    persisted_agent_preset = str(
        (agent_session.context_state or {}).get("agent_preset") or ""
    ).strip()
    persisted_harness_worker = assigned_harness_worker(agent_session.context_state)
    harness_worker_url = select_harness_worker(
        harness_affinity_key,
        assigned_worker=persisted_harness_worker or harness_worker_url,
    )
    # A previously committed DSH selection is only a resume hint.  A brand
    # new session with no hint must reach DSH without an invented WangH mode.
    agent_preset = requested_agent_preset or persisted_agent_preset or None
    if api_request:
        harness_session = {
            "mode": "continue" if previous_run is not None else "new",
            "session_id": harness_session_id,
        }
    else:
        force_continue = bool(metadata.get("dsh_native"))
        parent_response, has_parent_response = (
            (None, False)
            if force_continue
            else _parent_response(resolved_chat_id, metadata)
        )
        if requested_harness_session_id:
            harness_session = {
                "mode": "continue",
                "session_id": harness_session_id,
            }
        else:
            harness_session = _harness_session_plan(
                user_id=user_id,
                chat_id=resolved_chat_id,
                message_id=resolved_message_id,
                context_state=agent_session.context_state,
                parent_response=parent_response,
                has_parent_response=has_parent_response,
                force_continue=force_continue,
            )
    encrypted_payload = encrypt_json(
        _minimal_agent_payload(
            model_id=model_id,
            form_data=form_data,
            metadata=metadata,
            api_request=api_request,
        )
    )
    run, created = Agents.create_run(
        session_id=agent_session.id,
        user_id=user_id,
        chat_id=resolved_chat_id,
        message_id=resolved_message_id,
        model_id=model_id,
        protocol=protocol,
        request_payload=encrypted_payload,
        config={
            "workspace_id": workspace.id,
            "terminal_id": workspace.terminal_id,
            "terminal_policy_id": workspace.policy_id,
            # One provisioned Agent/Terminal is reused per user. Isolation
            # between ordinary chats and shared projects is a cwd concern.
            "terminal_context_id": "default",
            "cwd": conversation_workspace_path(
                metadata.get("project_id"),
                user_id,
                resolved_chat_id,
            ),
            "limits": workspace_limits(),
            "agent_preset": agent_preset,
            "harness_worker_url": harness_worker_url,
            "harness_session": harness_session,
        },
    )
    if created:
        Agents.append_event(
            run.id,
            "run.queued",
            {
                "model_id": model_id,
                "protocol": protocol,
                "workspace_id": workspace.id,
            },
            turn=1,
            step=0,
            dedupe_key="run:queued",
        )
    return run, created


def load_agent_run_payload(run_id: str) -> dict:
    token = Agents.get_encrypted_payload(run_id)
    if not token:
        raise ValueError("Agent run payload not found")
    payload = decrypt_json(token)
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Unsupported agent run payload version")
    return payload


def load_agent_resume_response(
    run_id: str, *, resume_cursor: Any = _RESUME_CURSOR_UNSET
) -> Optional[dict]:
    replay = (
        Agents.get_latest_replay_state(run_id)
        if resume_cursor is _RESUME_CURSOR_UNSET
        else resume_cursor
    )
    if not replay or replay.get("kind") not in (None, "response"):
        return None
    state = decrypt_json(replay["replay_state"])
    if not isinstance(state, dict):
        return None

    if isinstance(state.get("response"), dict):
        response = copy.deepcopy(state["response"])
    elif isinstance(state.get("choices"), list):
        response = copy.deepcopy(state)
    elif isinstance(state.get("output"), list):
        response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        **(
                            {"tool_calls": copy.deepcopy(state.get("tool_calls"))}
                            if state.get("tool_calls")
                            else {}
                        ),
                    }
                }
            ],
            "output": copy.deepcopy(state["output"]),
        }
    else:
        return None

    event_data = replay.get("data") or {}
    if event_data.get("usage") and not response.get("usage"):
        response["usage"] = copy.deepcopy(event_data["usage"])
    if event_data.get("provider_response_id"):
        response["provider_response_id"] = str(event_data["provider_response_id"])
    return {
        "event_type": replay["type"],
        "event_seq": replay["seq"],
        "response": response,
    }


def load_agent_resume_request(
    run_id: str, *, resume_cursor: Any = _RESUME_CURSOR_UNSET
) -> Optional[dict]:
    pending = (
        Agents.get_pending_provider_request(run_id)
        if resume_cursor is _RESUME_CURSOR_UNSET
        else resume_cursor
    )
    if not pending or pending.get("kind") not in (None, "request"):
        return None
    state = decrypt_json(pending["replay_state"])
    request_payload = state.get("request") if isinstance(state, dict) else None
    if not isinstance(request_payload, dict):
        return None
    return {
        "provider_call_id": pending["provider_call_id"],
        "purpose": pending["purpose"],
        "turn": pending["turn"],
        "step": pending["step"],
        "request": request_payload,
        "resume_state": (
            state.get("resume_state")
            if isinstance(state.get("resume_state"), dict)
            else {}
        ),
    }


async def enqueue_agent_run(redis, run_id: str, *, attempt: int = 0) -> None:
    if redis is None:
        raise RuntimeError("Agent runtime requires Redis")
    item = json.dumps(
        {"version": 1, "run_id": run_id, "attempt": max(0, int(attempt))},
        separators=(",", ":"),
    )
    pipe = redis.pipeline()
    pipe.lpush(AGENT_QUEUE_KEY, item)
    pipe.publish(AGENT_WAKE_CHANNEL, run_id)
    await pipe.execute()


async def cancel_agent_run(redis, run: AgentRunModel) -> None:
    if run.status == "cancelled":
        Agents.append_event(
            run.id,
            "run.cancelled",
            {},
            turn=run.current_turn,
            step=run.current_step,
            dedupe_key="run:cancelled",
        )
    if redis is not None:
        await redis.publish(
            AGENT_CANCEL_CHANNEL,
            json.dumps({"version": 1, "run_id": run.id, "task_id": run.task_id}),
        )


def attach_run_metadata(metadata: dict, run: AgentRunModel) -> None:
    metadata["agent_run_id"] = run.id
    metadata["agent_session_id"] = run.session_id
    metadata["agent_task_id"] = run.task_id
    metadata["agent_turn"] = run.current_turn
    metadata["agent_step"] = run.current_step
    params = metadata.get("params")
    if not isinstance(params, dict):
        params = {}
        metadata["params"] = params
    params["function_calling"] = "native"
    if run.lease_owner:
        metadata["agent_lease_owner"] = run.lease_owner
        metadata["agent_lease_generation"] = run.lease_generation


def record_request_snapshot(metadata: dict, form_data: dict) -> None:
    run_id = metadata.get("agent_run_id")
    turn = int(metadata.get("agent_turn") or 1)
    if not run_id:
        return
    Agents.append_event(
        run_id,
        "request.snapshot",
        {
            "model": form_data.get("model"),
            "messages": _json_value(form_data.get("messages") or []),
            "tools": _json_value(form_data.get("tools") or []),
            "context_budget": _json_value(metadata.get("context_budget") or {}),
            "terminal_id": metadata.get("terminal_id"),
        },
        turn=turn,
        dedupe_key=f"turn:{turn}:request",
        **agent_lease_kwargs(metadata),
    )


def next_provider_step(
    metadata: dict,
    *,
    purpose: str = "chat",
    request_payload: Optional[dict] = None,
    resume_state: Optional[dict] = None,
) -> tuple[Optional[str], Optional[int], Optional[int]]:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return None, None, None
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0) + 1
    metadata["agent_step"] = step
    provider_call_id = uuid.uuid4().hex
    cumulative_usage = _agent_usage(metadata)
    request_snapshot = _json_value(request_payload or {})
    encoded_request = json.dumps(
        request_snapshot,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    Agents.append_event(
        run_id,
        "provider.started",
        {
            "provider_call_id": provider_call_id,
            "purpose": purpose,
            "model": request_snapshot.get("model"),
            "stream": bool(request_snapshot.get("stream")),
            "message_count": len(request_snapshot.get("messages") or []),
            "tool_count": len(request_snapshot.get("tools") or []),
            "request_sha256": hashlib.sha256(encoded_request).hexdigest(),
        },
        turn=turn,
        step=step,
        dedupe_key=f"provider:{provider_call_id}:started",
        replay_state=encrypt_json(
            {
                "version": 1,
                "request": request_snapshot,
                "resume_state": _json_value(resume_state or {}),
                "cumulative_usage": cumulative_usage,
            }
        ),
        **agent_lease_kwargs(metadata),
    )
    return provider_call_id, turn, step


def record_provider_failed(
    metadata: dict,
    *,
    provider_call_id: Optional[str],
    turn: Optional[int],
    step: Optional[int],
    error: Any,
    retryable: bool = False,
) -> None:
    run_id = metadata.get("agent_run_id")
    if not run_id or not provider_call_id or turn is None or step is None:
        return
    Agents.append_event(
        run_id,
        "provider.failed",
        {
            "provider_call_id": provider_call_id,
            "error": _json_value(error),
            "retryable": retryable,
        },
        turn=turn,
        step=step,
        dedupe_key=f"provider:{provider_call_id}:failed",
        **agent_lease_kwargs(metadata),
    )


def record_provider_completed(
    metadata: dict,
    *,
    provider_call_id: Optional[str],
    turn: Optional[int],
    step: Optional[int],
    usage: Optional[dict],
    replay_state: Any = None,
    provider_response_id: Optional[str] = None,
) -> Optional[dict]:
    run_id = metadata.get("agent_run_id")
    if not run_id or not provider_call_id or turn is None or step is None:
        return None
    normalized = normalize_usage(usage or {})
    cumulative_usage = merge_usage(_agent_usage(metadata), normalized)
    replay_state = _replay_state_with_usage(replay_state, cumulative_usage)
    replay_token = encrypt_json(replay_state) if replay_state is not None else None
    run = Agents.get_run(run_id)
    if run:
        provider = run.protocol.split("-", 1)[0]
        response_key = provider_response_id or provider_call_id
        Agents.commit_provider_completion(
            run_id=run.id,
            user_id=run.user_id,
            provider=provider,
            provider_call_id=provider_call_id,
            turn=turn,
            step=step,
            replay_state=replay_token,
            provider_response_id=provider_response_id,
            idempotency_key=f"{turn}:{step}:{response_key}",
            usage=normalized,
            **agent_lease_kwargs(metadata),
        )
        metadata["_agent_cumulative_usage"] = cumulative_usage
        return cumulative_usage
    return None


def record_tool_call(
    metadata: dict,
    *,
    name: str,
    call_id: str,
    arguments: str,
    tool_type: Optional[str],
    call_index: int = 0,
) -> Optional[AgentJobModel]:
    run_id = metadata.get("agent_run_id")
    user_id = metadata.get("user_id")
    if not run_id or not user_id:
        return None
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    operation_key = tool_idempotency_key(
        metadata, call_id=call_id, call_index=call_index
    )
    Agents.append_event(
        run_id,
        "tool.called",
        {
            "call_id": call_id,
            "name": name,
            "arguments": arguments,
            "tool_type": tool_type or "tool",
            "call_index": call_index,
            "idempotency_key": operation_key,
        },
        turn=turn,
        step=step,
        dedupe_key=f"{operation_key}:called",
        **agent_lease_kwargs(metadata),
    )
    return Agents.start_job(
        run_id=run_id,
        user_id=user_id,
        kind=tool_type or "tool",
        label=name,
        turn=turn,
        step=step,
        request={
            "call_id": call_id,
            "call_index": call_index,
            "arguments": arguments,
        },
        resource_limits=workspace_limits() if tool_type == "terminal" else {},
        idempotency_key=operation_key,
        **agent_lease_kwargs(metadata),
    )


def record_tool_result(
    metadata: dict,
    *,
    name: str,
    call_id: str,
    result: Any,
    job: Optional[AgentJobModel],
    error: Optional[str] = None,
    files: Optional[list] = None,
    embeds: Optional[list] = None,
    call_index: int = 0,
) -> None:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return
    result_value = _json_value(result)
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    operation_key = tool_idempotency_key(
        metadata, call_id=call_id, call_index=call_index
    )
    if job is not None:
        job_result = {
            "output": result_value,
            **({"files": _json_value(files)} if files else {}),
            **({"embeds": _json_value(embeds)} if embeds else {}),
        }
        Agents.commit_tool_completion(
            run_id=run_id,
            job_id=job.id,
            call_id=call_id,
            name=name,
            turn=turn,
            step=step,
            result=result_value,
            job_result=job_result,
            error=error,
            **agent_lease_kwargs(metadata),
        )
        return

    Agents.append_event(
        run_id,
        "tool.completed",
        {
            "call_id": call_id,
            "name": name,
            "result": result_value,
            **({"files": _json_value(files)} if files else {}),
            **({"embeds": _json_value(embeds)} if embeds else {}),
            **({"error": error} if error else {}),
        },
        turn=turn,
        step=step,
        dedupe_key=f"{operation_key}:completed",
        surface_op="append",
        **agent_lease_kwargs(metadata),
    )


def canonical_blocks(output: Any, content: Any = "") -> list[dict]:
    blocks: list[dict] = []
    if isinstance(output, list):
        for raw_item in output:
            if not isinstance(raw_item, dict):
                continue
            item = _json_value(raw_item)
            item_type = item.get("type")
            if item_type == "message":
                text = "".join(
                    str(part.get("text") or "")
                    for part in item.get("content", [])
                    if isinstance(part, dict)
                    and part.get("type") in {"output_text", "text"}
                )
                if text:
                    blocks.append({"type": "text", "text": text})
            elif item_type in {"reasoning", "thinking", "redacted_thinking"}:
                source = item.get("summary") or item.get("content") or []
                text = "".join(
                    str(part.get("text") or part.get("thinking") or "")
                    for part in source
                    if isinstance(part, dict)
                )
                blocks.append(
                    {
                        "type": "reasoning",
                        "text": text,
                        **(
                            {"duration": item["duration"]}
                            if item.get("duration") is not None
                            else {}
                        ),
                    }
                )
            elif item_type in {"function_call", "tool_call"}:
                blocks.append(
                    {
                        "type": "tool_call",
                        "id": item.get("call_id") or item.get("id") or "",
                        "name": item.get("name") or "",
                        "arguments": item.get("arguments") or "{}",
                    }
                )
            elif item_type == "function_call_output":
                blocks.append(
                    {
                        "type": "tool_result",
                        "tool_call_id": item.get("call_id") or "",
                        "content": _json_value(item.get("output") or []),
                    }
                )
    if not blocks and content:
        blocks.append({"type": "text", "text": str(content)})
    return blocks


def record_assistant_completed(
    metadata: dict,
    *,
    output: Any,
    content: Any,
    usage: Optional[dict],
    replay_state: Any = None,
    provider_response_id: Optional[str] = None,
) -> None:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return
    turn = int(metadata.get("agent_turn") or 1)
    step = int(metadata.get("agent_step") or 0)
    cumulative_usage = normalize_usage(usage or _agent_usage(metadata))
    replay_state = _replay_state_with_usage(replay_state, cumulative_usage)
    Agents.append_event(
        run_id,
        "assistant.completed",
        {
            "message_id": metadata.get("message_id"),
            "blocks": canonical_blocks(output, content),
            "usage": cumulative_usage,
            **(
                {"provider_response_id": provider_response_id}
                if provider_response_id
                else {}
            ),
        },
        turn=turn,
        step=step,
        dedupe_key=f"turn:{turn}:assistant",
        replay_state=encrypt_json(replay_state) if replay_state is not None else None,
        surface_op="append",
        **agent_lease_kwargs(metadata),
    )


def finish_agent_run(
    metadata: dict,
    status: str,
    *,
    error: Optional[dict | str] = None,
) -> Optional[AgentRunModel]:
    run_id = metadata.get("agent_run_id")
    if not run_id:
        return None
    terminal_status = "cancelled" if status in {"cancelled", "canceled"} else status
    if terminal_status not in {"completed", "failed", "cancelled"}:
        terminal_status = "failed"
    return Agents.finish_run(
        run_id,
        terminal_status,
        error=error,
        event_data={"error": _json_value(error)} if error else {},
        turn=int(metadata.get("agent_turn") or 1),
        step=int(metadata.get("agent_step") or 0),
        **agent_lease_kwargs(metadata),
    )
