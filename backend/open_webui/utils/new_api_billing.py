"""Authoritative usage lookup for a New API relay.

The response header ``X-Oneapi-Request-Id`` is the stable join key between the
provider response and New API's official ``GET /api/log/token`` response. New
API reports quota in ``QuotaPerUnit`` points;
The original quota is retained with the billing multiplier chosen when the
receipt is ingested. No local token-price estimate is used for settlement.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from numbers import Number
from typing import Any, Awaitable, Callable, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from open_webui.env import AIOHTTP_CLIENT_SESSION_SSL, AIOHTTP_CLIENT_TIMEOUT
from open_webui.utils.billing_policy import (
    billing_model_metadata, model_cost_multiplier,
)
from open_webui.utils.billing_settings import BillingSettings, load_billing_settings
from open_webui.utils.response import USAGE_COST_KEYS

log = logging.getLogger(__name__)

NEW_API_REQUEST_ID_HEADER = "X-Oneapi-Request-Id"
NEW_API_QUOTA_PER_UNIT = 500000
NEW_API_BILLING_PENDING = "new_api_billing_pending"
_DEFAULT_CACHE_TTL_SECONDS = 15.0
_DEFAULT_MAX_CACHE_ENTRIES = 4096


def normalize_new_api_base_url(base_url: str) -> str:
    """Return the deployment root used by ``/api/log/token``.

    Provider connections are normally configured as ``.../v1``.  Only a
    terminal ``/v1`` segment is removed, preserving deployment prefixes such
    as ``/openai/v1``.
    """

    value = str(base_url or "").strip().rstrip("/")
    if not value:
        return ""
    parts = urlsplit(value)
    path = parts.path.rstrip("/")
    if path in {"/v1", "/v1beta"}:
        path = ""
    else:
        for suffix in ("/v1beta", "/v1"):
            if path.endswith(suffix):
                path = path[: -len(suffix)].rstrip("/")
                break
    # Query parameters belong to the provider request, not the log endpoint;
    # credentials are supplied via Authorization/query compatibility below.
    return urlunsplit((parts.scheme, parts.netloc, path, "", "")).rstrip("/")


def new_api_endpoint_identity(base_url: str) -> str:
    """Return a non-secret identity suitable for durable receipt metadata.

    Provider URLs occasionally arrive with userinfo or query credentials.
    The request path may still use the full URL, but a database receipt only
    needs to match the configured endpoint after restart and must never retain
    those credentials.
    """
    root = normalize_new_api_base_url(base_url)
    if not root:
        return ""
    parts = urlsplit(root)
    hostname = parts.hostname
    if not hostname:
        return root
    host = (
        f"[{hostname}]"
        if ":" in hostname and not hostname.startswith("[")
        else hostname
    )
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", "")).rstrip("/")


def new_api_log_url(base_url: str) -> str:
    root = normalize_new_api_base_url(base_url)
    if not root:
        return ""
    parts = urlsplit(root)
    path = f"{parts.path.rstrip('/')}/api/log/token"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def extract_new_api_request_id(headers: Any) -> str | None:
    """Read ``X-Oneapi-Request-Id`` case-insensitively from any mapping."""

    if headers is None:
        return None
    try:
        value = headers.get(NEW_API_REQUEST_ID_HEADER)
    except AttributeError:
        value = None
    if value not in {None, ""}:
        return str(value).strip() or None
    try:
        for key, candidate in headers.items():
            if str(key).lower() == NEW_API_REQUEST_ID_HEADER.lower():
                text = str(candidate).strip()
                return text or None
    except AttributeError:
        pass
    return None


def _as_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    """Return the first explicitly reported value from a provider payload."""

    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _as_number(value: Any) -> Number | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def new_api_quota_cost(value: Any) -> Decimal | None:
    """Convert New API's non-negative consume quota into ledger units."""

    quota = _as_number(value)
    if quota is None or quota < 0:
        return None
    return Decimal(quota) / Decimal(NEW_API_QUOTA_PER_UNIT)


def new_api_billed_cost(usage: Any) -> Decimal | None:
    """Read the balance deduction without repricing historical receipts."""
    if not isinstance(usage, dict):
        return None
    amount = new_api_quota_cost(usage.get("new_api_quota"))
    tool = usage.get('web_tool_billing')
    if isinstance(tool, dict):
        if (amount is None or tool.get('tool') not in {'search', 'fetch'}
                or tool.get('quantity') != 1):
            return None
        if tool.get('pricing_source') == 'new_api':
            return amount
        # Preserve historical receipts written by the earlier fixed-price
        # contract; new requests never populate this local coefficient.
        coefficient = _as_number(tool.get('coefficient'))
        if (tool.get('unit_base') != '1'
                or coefficient is None or coefficient <= 0 or coefficient > 100):
            return None
        return coefficient
    multiplier = _as_number(usage.get("new_api_billing_multiplier", 1))
    if amount is None or multiplier is None or multiplier <= 0:
        return None
    return amount * multiplier


def stored_new_api_log(provider_usage: Any) -> dict[str, Any] | None:
    """Read relay or completion-wrapper receipts, including historical titles."""
    if not isinstance(provider_usage, dict):
        return None
    entry = provider_usage.get("new_api_log")
    if isinstance(entry, dict):
        return entry
    nested = provider_usage.get("provider_usage")
    entry = nested.get("new_api_log") if isinstance(nested, dict) else None
    return entry if isinstance(entry, dict) else None


def authoritative_new_api_cost(usage: Any) -> dict[str, Any]:
    """Project one settled receipt using the amount deducted from the balance."""

    if not isinstance(usage, dict):
        return {}
    request_id = str(usage.get("new_api_request_id") or "").strip()
    quota = _as_number(usage.get("new_api_quota"))
    billed_amount = new_api_billed_cost(usage)
    if (
        usage.get("new_api_billing_source") != "new_api"
        or usage.get(NEW_API_BILLING_PENDING) is True
        or not request_id
        or billed_amount is None
    ):
        return {}
    return {
        "new_api_quota": _json_number(quota),
        "new_api_quota_per_unit": NEW_API_QUOTA_PER_UNIT,
        "new_api_request_id": request_id,
        "new_api_billing_source": "new_api",
        **({"new_api_billing_multiplier": usage["new_api_billing_multiplier"]}
           if "new_api_billing_multiplier" in usage else {}),
        **({'web_tool_billing': copy.deepcopy(usage['web_tool_billing'])}
           if isinstance(usage.get('web_tool_billing'), dict) else {}),
        "total_cost": float(billed_amount),
        "total_price": float(billed_amount),
    }


def _json_number(value: Number | None) -> int | float | str | None:
    """Keep response payloads JSON serializable without losing exact strings."""

    if value is None:
        return None
    if isinstance(value, Decimal):
        # A float is useful to OpenAI-compatible clients; the original exact
        # quota remains available in ``new_api_quota``/``new_api_other``.
        return float(value)
    if isinstance(value, (int, float)):
        return value
    return str(value)


def _parse_other(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return copy.deepcopy(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return copy.deepcopy(parsed) if isinstance(parsed, dict) else {}
    return {}


def _usage_sources(
    log_entry: dict[str, Any], other: dict[str, Any]
) -> tuple[dict[str, Any], ...]:
    """Return explicit New API usage containers in precedence order.

    New API deployments have serialized provider usage both directly in
    ``other`` and under a small set of structured envelopes.  Expand only
    those known containers: arbitrary recursive searching would let a prompt
    or diagnostic string masquerade as accounting data.
    """

    sources: list[dict[str, Any]] = [log_entry, other]
    for keys in (
        ("usage", "usageMetadata", "provider_usage", "providerUsage"),
        ("prompt_tokens_details", "input_tokens_details", "completion_tokens_details", "output_tokens_details"),
    ):
        for source in tuple(sources):
            for key in keys:
                nested = source.get(key)
                if isinstance(nested, dict) and nested not in sources:
                    sources.append(nested)
    return tuple(sources)


def _first_usage_value(sources: tuple[dict[str, Any], ...], *keys: str) -> Any:
    for source in sources:
        value = _first_present(source, *keys)
        if value is not None:
            return value
    return None


def _iter_request_id_values(value: Any, key_hint: str = "") -> Iterable[str]:
    """Yield request IDs from known structured log fields only.

    We intentionally do not search arbitrary serialized text.  A substring
    match in a prompt, error message, or debug field is not proof that the log
    belongs to this provider response.
    """

    if isinstance(value, dict):
        for key, child in value.items():
            normalized = "".join(
                character for character in str(key).lower() if character.isalnum()
            )
            if normalized in {
                "requestid",
                "oneapirequestid",
                "upstreamrequestid",
                "xoneapirequestid",
            }:
                if isinstance(child, (str, int)) and not isinstance(child, bool):
                    candidate = str(child).strip()
                    if candidate:
                        yield candidate
            elif isinstance(child, (dict, list)):
                yield from _iter_request_id_values(child, str(key))
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, (dict, list)):
                yield from _iter_request_id_values(child, key_hint)


def log_matches_request_id(log_entry: Any, request_id: str) -> bool:
    """Match a New API log only when a structured ID equals ``request_id``."""

    target = str(request_id or "").strip()
    if not target or not isinstance(log_entry, dict):
        return False
    for key in ("request_id", "upstream_request_id", "requestId", "upstreamRequestId"):
        value = log_entry.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            if str(value).strip() == target:
                return True
    return any(
        value == target
        for value in _iter_request_id_values(_parse_other(log_entry.get("other")))
    )


def _request_id_from_log(log_entry: dict[str, Any]) -> str:
    for key in ("request_id", "upstream_request_id", "requestId", "upstreamRequestId"):
        value = log_entry.get(key)
        if value not in {None, ""} and not isinstance(value, bool):
            return str(value).strip()
    for value in _iter_request_id_values(_parse_other(log_entry.get("other"))):
        return value
    return ""


def _extract_logs(payload: Any) -> list[dict[str, Any]]:
    """Accept every envelope used by supported New API releases."""

    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("items", "logs", "list", "data"):
            nested = data.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
        return [data]
    for key in ("items", "logs", "list"):
        nested = payload.get(key)
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
    return []


def select_new_api_log(payload: Any, request_id: str) -> Optional[dict[str, Any]]:
    """Select the newest consume log with an exact request ID match."""

    target = str(request_id or "").strip()
    return select_new_api_logs(payload, {target}).get(target)


def select_new_api_logs(
    payload: Any, request_ids: Iterable[str]
) -> dict[str, dict[str, Any]]:
    """Match a batch in one pass, parsing each log's structured IDs once."""

    targets = {str(value or "").strip() for value in request_ids}
    targets.discard("")
    if not targets:
        return {}
    selected: dict[str, dict[str, Any]] = {}
    for entry in _extract_logs(payload):
        if _as_int(entry.get("type")) != 2:
            continue
        matched = set()
        for key in ("request_id", "upstream_request_id", "requestId", "upstreamRequestId"):
            value = entry.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                candidate = str(value).strip()
                if candidate in targets:
                    matched.add(candidate)
        if matched != targets:
            matched.update(targets.intersection(
                _iter_request_id_values(_parse_other(entry.get("other")))
            ))
        rank = (_as_int(entry.get("created_at")), _as_int(entry.get("id")))
        for target in matched:
            previous = selected.get(target)
            if previous is None or rank > (
                _as_int(previous.get("created_at")), _as_int(previous.get("id"))
            ):
                selected[target] = entry
    # Copy only winning rows; callers may enrich a receipt independently.
    return {target: copy.deepcopy(entry) for target, entry in selected.items()}


def new_api_log_usage(log_entry: dict[str, Any], *, model: dict | None = None, settings: BillingSettings | None = None) -> dict[str, Any]:
    """Project a raw New API log into disjoint Harness usage buckets.

    ``quota`` is retained with the model's billing multiplier. ``usage_semantic``
    (or the legacy ``claude`` flag) distinguishes
    uncached Anthropic input from inclusive OpenAI prompt counts. The raw
    log remains attached for audit/replay.
    """

    other = _parse_other(log_entry.get("other"))
    sources = _usage_sources(log_entry, other)
    # One-API/New API releases have used both OpenAI snake_case and Gemini
    # camelCase names in the token log.  Prefer top-level values, then the
    # structured ``other`` payload, without treating a present zero as
    # missing.  Token values are provider facts and must never be estimated.
    # DSH's TokenUsage vocabulary is already disjoint: ``inputTokens`` is
    # uncached input and the cache buckets are additional.  Prefer that shape
    # when New API preserved it in ``other`` instead of folding it back into a
    # provider-specific prompt total.
    dsh_input_value = _first_usage_value(
        sources,
        "uncachedInputTokens",
        "inputTokens",
    )

    prompt_value = _first_usage_value(
        sources,
        "prompt_tokens",
        "input_tokens",
        "promptTokenCount",
        "prompt_token_count",
    )
    prompt = _as_int(dsh_input_value if dsh_input_value is not None else prompt_value)

    completion_value = _first_usage_value(
        sources,
        "outputTokens",
        "completion_tokens",
        "output_tokens",
        "completionTokenCount",
    )
    candidates_value = (
        _first_usage_value(sources, "candidatesTokenCount", "candidates_token_count")
        if completion_value is None else None
    )
    completion = _as_int(completion_value if completion_value is not None else candidates_value)

    cache_value = _first_usage_value(
        sources,
        "cacheReadTokens",
        "cache_tokens",
        "cache_read_tokens",
        "cache_read_input_tokens",
        "cached_tokens",
        "cachedContentTokenCount",
        "cached_content_token_count",
    )
    cache_tokens = _as_int(cache_value)

    cache_write_value = _first_usage_value(
        sources,
        "cacheWriteTokens",
        "cache_write_tokens",
        "cache_creation_tokens",
        "cache_creation_input_tokens",
        "cached_tokens_write",
    )
    if cache_write_value is None:
        cache_write_value = sum(
            _as_int(_first_usage_value(sources, key))
            for key in ("cache_creation_tokens_5m", "cache_creation_tokens_1h")
        )

    reasoning_value = _first_usage_value(
        sources,
        "reasoningTokens",
        "reasoning_tokens",
        "reasoning_token_count",
        "thoughtsTokenCount",
    )
    reasoning = _as_number(reasoning_value)
    reasoning_tokens = (
        int(reasoning)
        if reasoning is not None and reasoning >= 0 and reasoning == reasoning.to_integral_value()
        else None
    )
    # Raw Gemini candidates exclude thoughts; native/OpenAI output already includes them.
    if candidates_value is not None and reasoning_tokens is not None:
        completion += reasoning_tokens
    cache_write_tokens = _as_int(cache_write_value)
    input_total_value = _first_usage_value(sources, "input_tokens_total")
    semantic = _first_usage_value(sources, "usage_semantic")
    anthropic_input = semantic == "anthropic" or (
        semantic is None and _first_usage_value(sources, "claude") is True
    )
    if dsh_input_value is not None:
        uncached = prompt
        billed_input = uncached + cache_tokens + cache_write_tokens
    elif input_total_value is not None:
        billed_input = _as_int(input_total_value)
        uncached = max(0, billed_input - cache_tokens - cache_write_tokens)
    elif anthropic_input:
        uncached = prompt
        billed_input = uncached + cache_tokens + cache_write_tokens
    else:
        uncached = max(0, prompt - cache_tokens - cache_write_tokens)
        billed_input = prompt
    usage: dict[str, Any] = {
        "input_tokens": billed_input,
        "prompt_tokens": billed_input,
        "uncached_input_tokens": uncached,
        "cache_read_tokens": cache_tokens,
        "cache_write_tokens": cache_write_tokens,
        "output_tokens": completion,
        "completion_tokens": completion,
        "provider_usage": {"new_api_log": copy.deepcopy(log_entry)},
    }
    if reasoning_tokens is not None:
        usage["reasoning_tokens"] = reasoning_tokens
    # Preserve an explicitly reported total only.  New API logs commonly omit
    # it, and the migration contract forbids synthesizing it from buckets.
    total = _first_usage_value(
        sources,
        "totalTokens",
        "total_tokens",
        "totalTokenCount",
        "total_token_count",
        "token_count",
    )
    if total is not None:
        usage["total_tokens"] = _as_int(total)

    request_id = _request_id_from_log(log_entry)
    if request_id not in {None, ""}:
        usage["provider_response_id"] = str(request_id)

    # Only the consume row's top-level quota is monetary authority. Provider
    # metadata nested in ``other`` is retained for audit but never billed.
    quota_value = log_entry.get("quota")
    quota = _as_number(quota_value)
    multiplier = model_cost_multiplier(log_entry.get("model_name"), model, settings=settings)
    billed_cost = new_api_billed_cost({
        "new_api_quota": quota, "new_api_billing_multiplier": multiplier,
    })
    if billed_cost is not None:
        usage["new_api_quota"] = _json_number(quota)
        usage["new_api_quota_per_unit"] = NEW_API_QUOTA_PER_UNIT
        usage["new_api_billing_multiplier"] = str(multiplier)
        usage["total_cost"] = float(billed_cost)
        usage["total_price"] = usage["total_cost"]
    usage["new_api_request_id"] = request_id
    usage["new_api_billing_source"] = "new_api"

    if other:
        usage["new_api_other"] = other
    return usage


def new_api_log_cost(log_entry: dict[str, Any]) -> dict[str, Any]:
    return authoritative_new_api_cost(new_api_log_usage(log_entry))


def _discard_unverified_cost(usage: dict[str, Any]) -> None:
    for key in (
        *USAGE_COST_KEYS,
        "cost_detail",
        "new_api_quota",
        "new_api_quota_per_unit",
        "new_api_billing_multiplier",
        "web_tool_billing",
    ):
        usage.pop(key, None)


def mark_new_api_billing_pending(
    usage: dict[str, Any] | None, request_id: str
) -> dict[str, Any]:
    """Mark a response pending and discard unverified monetary fields."""

    result = dict(usage) if isinstance(usage, dict) else {}
    _discard_unverified_cost(result)
    result.setdefault("input_tokens", 0)
    result.setdefault("prompt_tokens", result.get("input_tokens", 0))
    result.setdefault("output_tokens", 0)
    result.setdefault("completion_tokens", result.get("output_tokens", 0))
    result["new_api_request_id"] = str(request_id).strip()
    result["new_api_billing_source"] = "new_api"
    result[NEW_API_BILLING_PENDING] = True
    return result


def _merge_provider_usage(
    original: dict[str, Any], authoritative: dict[str, Any]
) -> dict[str, Any]:
    merged = {**original, **authoritative}
    left = original.get("provider_usage")
    right = authoritative.get("provider_usage")
    if isinstance(left, dict) and isinstance(right, dict):
        merged["provider_usage"] = {**left, **right}
    elif isinstance(right, dict):
        merged["provider_usage"] = right
    return merged


def merge_new_api_billing_record(
    usage: dict[str, Any] | None,
    record: NewAPIBillingRecord,
    *,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Overlay one authoritative consume record onto a pending payload."""

    original = dict(usage) if isinstance(usage, dict) else {}
    _discard_unverified_cost(original)
    # New API can replace provider input/output buckets without reporting a
    # total. Do not retain an incompatible total from the provisional event.
    for key in ("total_tokens", "totalTokens", "totalTokenCount", "total_token_count"):
        original.pop(key, None)
    merged = _merge_provider_usage(original, record.usage)
    target = str(request_id or record.request_id).strip()
    merged["new_api_request_id"] = target
    merged["new_api_billing_source"] = "new_api"
    if new_api_quota_cost(merged.get("new_api_quota")) is None:
        return mark_new_api_billing_pending(merged, target)
    merged.pop(NEW_API_BILLING_PENDING, None)
    return merged


async def resolve_new_api_usage(
    usage: dict[str, Any] | None,
    *,
    base_url: str,
    api_key: str,
    headers: Any = None,
    request_id: str | None = None,
    session: aiohttp.ClientSession | None = None,
    wait_for_receipt: bool = False,
) -> tuple[dict[str, Any], NewAPIBillingRecord | None]:
    """Join a provider usage payload with its New API consume log.

    The returned pending marker is intentional: callers may still expose the
    provider response immediately, but ``CreditDeduct`` must not charge a
    local estimate while the authoritative log is unavailable.
    """

    target = str(request_id or extract_new_api_request_id(headers) or "").strip()
    original = dict(usage) if isinstance(usage, dict) else {}
    if not target:
        return original, None
    record = await lookup_new_api_billing(
        base_url=base_url,
        api_key=api_key,
        request_id=target,
        session=session,
    )
    if wait_for_receipt and record is None:
        # A successful reply can arrive before the token log is indexed.
        try:
            async with asyncio.timeout(15):
                for delay in (1, 3, 6):
                    await asyncio.sleep(delay)
                    record = await lookup_new_api_billing(
                        base_url=base_url, api_key=api_key, request_id=target, session=session,
                    )
                    if record is not None:
                        break
        except TimeoutError:
            pass
    if record is None:
        pending = mark_new_api_billing_pending(original, target)
        pending["new_api_base_url"] = new_api_endpoint_identity(base_url)
        return pending, None
    merged = merge_new_api_billing_record(original, record, request_id=target)
    merged["new_api_base_url"] = new_api_endpoint_identity(base_url)
    return merged, record


async def settle_credit_deduct_from_new_api(
    credit_deduct: Any,
    *,
    base_url: str,
    api_key: str,
    headers: Any = None,
    request_id: str | None = None,
    session: aiohttp.ClientSession | None = None,
) -> NewAPIBillingRecord | None:
    """Apply authoritative/pending usage to an active ``CreditDeduct``."""

    target = str(request_id or extract_new_api_request_id(headers) or "").strip()
    if not target or not base_url:
        return None
    current = credit_deduct.usage.model_dump(
        exclude_unset=True,
        exclude_none=True,
    )
    enriched, record = await resolve_new_api_usage(
        current,
        base_url=base_url,
        api_key=api_key,
        headers=headers,
        request_id=target,
        session=session,
    )
    credit_deduct.run({"choices": [], "usage": enriched})
    return record


@dataclass(frozen=True)
class NewAPIBillingRecord:
    """An exact New API log joined to one provider response."""

    request_id: str
    log: dict[str, Any]
    usage: dict[str, Any]
    cost: dict[str, Any]

    @classmethod
    def from_log(
        cls, request_id: str, log_entry: dict[str, Any]
    ) -> "NewAPIBillingRecord":
        settings, revision = load_billing_settings()
        usage = new_api_log_usage(log_entry, model=billing_model_metadata(log_entry.get("model_name"), revision=revision), settings=settings)
        return cls(
            request_id=str(request_id),
            log=copy.deepcopy(log_entry),
            usage=usage,
            cost=authoritative_new_api_cost(usage),
        )


def _records_from_snapshot(
    payload: Any, request_ids: Iterable[str]
) -> dict[str, NewAPIBillingRecord]:
    """Run matching and receipt metadata reads in the same worker thread.

    Billing settings/model reads open their own database sessions; no live
    session, HTTP client or resolver lock crosses the thread boundary.
    """
    return {
        target: NewAPIBillingRecord.from_log(target, entry)
        for target, entry in select_new_api_logs(payload, request_ids).items()
    }


async def _fetch_payload(
    *,
    url: str,
    api_key: str,
    session: aiohttp.ClientSession | None = None,
) -> Any:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession(
            trust_env=True,
            # This lookup runs under the reconciliation lock; never wait unbounded.
            timeout=aiohttp.ClientTimeout(total=min(AIOHTTP_CLIENT_TIMEOUT or 30, 30)),
        )
    try:
        assert session is not None
        async with session.get(
            url,
            headers=headers,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        ) as response:
            if response.status >= 400:
                log.warning(
                    "New API receipt lookup returned HTTP %s (Retry-After: %s)",
                    response.status,
                    response.headers.get("Retry-After", "unspecified"),
                )
                return None
            try:
                payload = await response.json(content_type=None)
            except (TypeError, ValueError, json.JSONDecodeError):
                log.warning("New API receipt lookup returned invalid JSON")
                return None
            if isinstance(payload, dict) and payload.get("success") is False:
                log.warning("New API receipt lookup returned success=false")
            return payload
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        log.warning("New API receipt lookup failed (%s)", type(error).__name__)
        return None
    finally:
        if owns_session and session is not None:
            await session.close()


class NewAPIBillingResolver:
    """Match request IDs against one coalesced official token-log snapshot."""

    def __init__(
        self,
        *,
        cache_ttl_seconds: float | None = None,
        max_cache_entries: int = _DEFAULT_MAX_CACHE_ENTRIES,
        fetcher: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        self.cache_ttl_seconds = max(
            0.0,
            float(
                _DEFAULT_CACHE_TTL_SECONDS
                if cache_ttl_seconds is None
                else cache_ttl_seconds
            ),
        )
        self.max_cache_entries = max(1, int(max_cache_entries))
        self.fetcher = fetcher
        self._snapshots: dict[tuple[str, str], asyncio.Task[Any]] = {}
        self._cache: dict[tuple[str, str, str], tuple[float, NewAPIBillingRecord]] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _key(base_url: str, api_key: str, request_id: str) -> tuple[str, str, str]:
        return (
            normalize_new_api_base_url(base_url),
            str(api_key or ""),
            str(request_id).strip(),
        )

    async def _clear_snapshot(
        self, key: tuple[str, str], task: asyncio.Task[Any]
    ) -> None:
        async with self._lock:
            if self._snapshots.get(key) is task:
                self._snapshots.pop(key, None)

    def _snapshot_done(self, key: tuple[str, str], task: asyncio.Task[Any]) -> None:
        try:
            asyncio.get_running_loop().create_task(self._clear_snapshot(key, task))
        except RuntimeError:
            pass

    async def _fetch_snapshot(
        self,
        root: str,
        api_key: str,
        session: aiohttp.ClientSession | None,
    ) -> Any:
        try:
            if self.fetcher is not None:
                return await self.fetcher(
                    url=new_api_log_url(root), api_key=api_key, session=session
                )
            return await _fetch_payload(
                url=new_api_log_url(root), api_key=api_key, session=None
            )
        except Exception:
            log.exception("New API token-log lookup failed")
            return None

    async def _snapshot(
        self,
        root: str,
        api_key: str,
        session: aiohttp.ClientSession | None,
    ) -> Any:
        key = (root, api_key)
        async with self._lock:
            task = self._snapshots.get(key)
            if task is None:
                task = asyncio.create_task(self._fetch_snapshot(root, api_key, session))
                self._snapshots[key] = task
                task.add_done_callback(
                    lambda completed, _key=key: self._snapshot_done(_key, completed)
                )
        return await asyncio.shield(task)

    async def _cached(self, key: tuple[str, str, str]) -> Optional[NewAPIBillingRecord]:
        now = time.monotonic()
        async with self._lock:
            cached = self._cache.get(key)
            if cached and now - cached[0] <= self.cache_ttl_seconds:
                return cached[1]
            self._cache.pop(key, None)
        return None

    async def _store(
        self, key: tuple[str, str, str], record: NewAPIBillingRecord
    ) -> None:
        async with self._lock:
            self._cache[key] = (time.monotonic(), record)
            if len(self._cache) > self.max_cache_entries:
                oldest = min(self._cache, key=lambda item: self._cache[item][0])
                self._cache.pop(oldest, None)

    async def lookup(
        self,
        *,
        base_url: str,
        api_key: str,
        request_id: str,
        session: aiohttp.ClientSession | None = None,
    ) -> Optional[NewAPIBillingRecord]:
        target = str(request_id or "").strip()
        root = normalize_new_api_base_url(base_url)
        if not root or not target:
            return None
        key = self._key(root, api_key, target)
        cached = await self._cached(key)
        if cached is not None:
            return cached
        payload = await self._snapshot(root, str(api_key or ""), session)
        records = await asyncio.to_thread(_records_from_snapshot, payload, {target})
        record = records.get(target)
        if record is None:
            return None
        await self._store(key, record)
        return record

    async def lookup_many(
        self,
        *,
        base_url: str,
        api_key: str,
        request_ids: Iterable[str],
        session: aiohttp.ClientSession | None = None,
    ) -> dict[str, NewAPIBillingRecord]:
        root = normalize_new_api_base_url(base_url)
        targets = {
            str(value or "").strip()
            for value in request_ids
            if str(value or "").strip()
        }
        if not root or not targets:
            return {}
        result: dict[str, NewAPIBillingRecord] = {}
        missing: set[str] = set()
        for target in targets:
            cached = await self._cached(self._key(root, api_key, target))
            if cached is None:
                missing.add(target)
            else:
                result[target] = cached
        if not missing:
            return result
        payload = await self._snapshot(root, str(api_key or ""), session)
        records = await asyncio.to_thread(_records_from_snapshot, payload, missing)
        for target, record in records.items():
            result[target] = record
            await self._store(self._key(root, api_key, target), record)
        return result


_DEFAULT_RESOLVER = NewAPIBillingResolver()


async def lookup_new_api_billing(
    *,
    base_url: str,
    api_key: str,
    request_id: str,
    session: aiohttp.ClientSession | None = None,
) -> Optional[NewAPIBillingRecord]:
    """Look up one exact New API request, coalescing duplicate callers."""

    return await _DEFAULT_RESOLVER.lookup(
        base_url=base_url,
        api_key=api_key,
        request_id=request_id,
        session=session,
    )


async def lookup_new_api_billing_batch(
    *,
    base_url: str,
    api_key: str,
    request_ids: Iterable[str],
    session: aiohttp.ClientSession | None = None,
) -> dict[str, NewAPIBillingRecord]:
    """Resolve a durable batch from one official token-log snapshot."""

    return await _DEFAULT_RESOLVER.lookup_many(
        base_url=base_url,
        api_key=api_key,
        request_ids=request_ids,
        session=session,
    )
