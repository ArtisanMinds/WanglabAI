"""Authoritative usage lookup for a New API relay.

New API commits the usage log asynchronously.  The response header
``X-Oneapi-Request-Id`` is the stable join key between the provider response
and ``GET /api/log/token``.  New API reports quota in ``QuotaPerUnit`` points;
Wanglab credits use the same unit as the existing credit ledger, so the
authoritative amount is ``quota / 500000``.  No local model price is used for
a request that carries a New API request id.
"""

from __future__ import annotations

import asyncio
import copy
import email.utils
import json
import logging
import os
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from numbers import Number
from typing import Any, Awaitable, Callable, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from open_webui.env import AIOHTTP_CLIENT_SESSION_SSL, AIOHTTP_CLIENT_TIMEOUT

log = logging.getLogger(__name__)

NEW_API_REQUEST_ID_HEADER = "X-Oneapi-Request-Id"
NEW_API_QUOTA_PER_UNIT = 500000
NEW_API_BILLING_PENDING = "new_api_billing_pending"
_DEFAULT_POLL_DELAYS_SECONDS = (0.0, 0.12, 0.35, 0.8, 1.5)
_DEFAULT_CACHE_TTL_SECONDS = 15.0
_DEFAULT_MAX_CACHE_ENTRIES = 4096
_DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 5.0
_MAX_RATE_LIMIT_COOLDOWN_SECONDS = 300.0


class _NewAPIRateLimited(Exception):
    """Internal signal carrying New API's requested retry delay."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("New API token-log endpoint returned HTTP 429")
        self.retry_after = retry_after


def _retry_after_seconds(value: Any) -> float:
    """Parse ``Retry-After`` without allowing an unbounded sleep/cooldown."""
    fallback = _DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
    if value in {None, ""}:
        return fallback
    try:
        seconds = float(str(value).strip())
    except (TypeError, ValueError):
        try:
            date = email.utils.parsedate_to_datetime(str(value))
            seconds = date.timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, IndexError):
            return fallback
    if seconds != seconds or seconds < 0:
        return fallback
    return min(_MAX_RATE_LIMIT_COOLDOWN_SECONDS, seconds)


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    if value != value or value < minimum:  # NaN and negative values
        return default
    return value


def _poll_delays() -> tuple[float, ...]:
    raw = os.environ.get("WANGLAB_NEW_API_BILLING_POLL_DELAYS", "")
    if not raw.strip():
        return _DEFAULT_POLL_DELAYS_SECONDS
    values: list[float] = []
    for item in raw.split(","):
        try:
            value = float(item.strip())
        except (TypeError, ValueError):
            continue
        if value >= 0 and value == value:
            values.append(value)
    return tuple(values) or _DEFAULT_POLL_DELAYS_SECONDS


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
    return urlunsplit((parts.scheme, parts.netloc, path, "", "")).rstrip(
        "/"
    )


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
    # Append the endpoint to the path component.  Concatenating strings would
    # place ``/api/log/token`` after a query string in provider URLs such as
    # ``https://gateway/v1?tenant=candidate``.
    parts = urlsplit(root)
    path = f"{parts.path.rstrip('/')}/api/log/token"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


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


def _usage_sources(log_entry: dict[str, Any], other: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Return explicit New API usage containers in precedence order.

    New API deployments have serialized provider usage both directly in
    ``other`` and under a small set of structured envelopes.  Expand only
    those known containers: arbitrary recursive searching would let a prompt
    or diagnostic string masquerade as accounting data.
    """

    sources: list[dict[str, Any]] = [log_entry, other]
    for source in tuple(sources):
        for key in ("usage", "usageMetadata", "provider_usage", "providerUsage"):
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
            normalized = "".join(character for character in str(key).lower() if character.isalnum())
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
    return any(value == target for value in _iter_request_id_values(_parse_other(log_entry.get("other"))))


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
    for key in ("items", "logs", "list"):
        nested = payload.get(key)
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
    return []


def select_new_api_log(payload: Any, request_id: str) -> Optional[dict[str, Any]]:
    """Select the newest consume log with an exact request ID match."""

    matches = [entry for entry in _extract_logs(payload) if log_matches_request_id(entry, request_id)]
    if not matches:
        return None
    # Prefer a consume record when an installation returns an error and a
    # consume row for the same ID, then choose the newest durable row.
    matches.sort(
        key=lambda entry: (
            1 if _as_int(entry.get("type")) == 2 else 0,
            _as_int(entry.get("created_at")),
            _as_int(entry.get("id")),
        ),
        reverse=True,
    )
    return copy.deepcopy(matches[0])


def new_api_log_usage(log_entry: dict[str, Any]) -> dict[str, Any]:
    """Project a raw New API log into disjoint Harness usage buckets.

    ``quota`` is retained verbatim and converted once to the Wanglab credit
    unit.  The raw log remains attached for audit/replay.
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
    prompt = _as_int(
        dsh_input_value if dsh_input_value is not None else prompt_value
    )

    completion_value = _first_usage_value(
        sources,
        "outputTokens",
        "completion_tokens",
        "output_tokens",
        "candidatesTokenCount",
        "candidates_token_count",
        "completionTokenCount",
    )
    completion = _as_int(completion_value)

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

    reasoning_value = _first_usage_value(
        sources,
        "reasoningTokens",
        "reasoning_tokens",
        "reasoning_token_count",
        "thoughtsTokenCount",
    )
    cache_write_tokens = _as_int(cache_write_value)
    if dsh_input_value is not None:
        uncached = prompt
        billed_input = uncached + cache_tokens + cache_write_tokens
    else:
        uncached = max(0, prompt - cache_tokens)
        billed_input = prompt
    usage: dict[str, Any] = {
        "input_tokens": billed_input,
        "prompt_tokens": billed_input,
        "uncached_input_tokens": uncached,
        "cache_read_tokens": cache_tokens,
        "cache_write_tokens": cache_write_tokens,
        "output_tokens": completion,
        "completion_tokens": completion,
        "reasoning_tokens": _as_int(reasoning_value),
        "provider_usage": {"new_api_log": copy.deepcopy(log_entry)},
    }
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

    quota_value = _first_usage_value(sources, "quota", "new_api_quota")
    quota = _as_number(quota_value)
    if quota is not None:
        usage["new_api_quota"] = _json_number(quota)
        usage["new_api_quota_per_unit"] = NEW_API_QUOTA_PER_UNIT
        # New API's quota is the authoritative billing value.  Keep this as a
        # JSON number so it can be forwarded through OpenAI-compatible APIs.
        usage["total_cost"] = float(Decimal(str(quota)) / Decimal(NEW_API_QUOTA_PER_UNIT))
        usage["total_price"] = usage["total_cost"]
    usage["new_api_request_id"] = request_id
    usage["new_api_billing_source"] = "new_api"

    # Preserve explicit channel metadata, but quota-derived cost remains the
    # canonical value when both are present.
    for source, destination in (
        ("cost", "cost"),
        ("total_cost", "total_cost"),
        ("total_price", "total_price"),
        ("cost_in_usd_ticks", "cost_in_usd_ticks"),
    ):
        value = other.get(source)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            if destination not in {"total_cost", "total_price"} or "total_cost" not in usage:
                usage[destination] = value
    if other:
        usage["new_api_other"] = other
    return usage


def new_api_log_cost(log_entry: dict[str, Any]) -> dict[str, Any]:
    usage = new_api_log_usage(log_entry)
    return {
        key: copy.deepcopy(usage[key])
        for key in (
            "new_api_quota",
            "new_api_quota_per_unit",
            "new_api_request_id",
            "new_api_billing_source",
            "cost",
            "total_cost",
            "total_price",
            "cost_in_usd_ticks",
            "new_api_other",
        )
        if key in usage
    }


def mark_new_api_billing_pending(
    usage: dict[str, Any] | None, request_id: str
) -> dict[str, Any]:
    """Mark a response so CreditDeduct cannot fall back to local pricing."""

    result = dict(usage) if isinstance(usage, dict) else {}
    result.setdefault("input_tokens", 0)
    result.setdefault("prompt_tokens", result.get("input_tokens", 0))
    result.setdefault("output_tokens", 0)
    result.setdefault("completion_tokens", result.get("output_tokens", 0))
    # Do not synthesize a price while the consume log is pending.  Explicit
    # cost fields already returned by the provider remain valid, however: the
    # migration contract gives provider accounting precedence over local model
    # prices.  Callers that create an estimate must mark it as local before
    # invoking this function; this module never creates one.
    result["new_api_request_id"] = str(request_id).strip()
    result["new_api_billing_source"] = "new_api"
    result[NEW_API_BILLING_PENDING] = True
    return result


def _merge_provider_usage(original: dict[str, Any], authoritative: dict[str, Any]) -> dict[str, Any]:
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
    merged = _merge_provider_usage(original, record.usage)
    merged.pop(NEW_API_BILLING_PENDING, None)
    merged["new_api_request_id"] = str(request_id or record.request_id).strip()
    merged["new_api_billing_source"] = "new_api"
    return merged


async def resolve_new_api_usage(
    usage: dict[str, Any] | None,
    *,
    base_url: str,
    api_key: str,
    headers: Any = None,
    request_id: str | None = None,
    session: aiohttp.ClientSession | None = None,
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
    if record is None:
        return mark_new_api_billing_pending(original, target), None
    merged = merge_new_api_billing_record(original, record, request_id=target)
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
    def from_log(cls, request_id: str, log_entry: dict[str, Any]) -> "NewAPIBillingRecord":
        usage = new_api_log_usage(log_entry)
        return cls(
            request_id=str(request_id),
            log=copy.deepcopy(log_entry),
            usage=usage,
            cost=new_api_log_cost(log_entry),
        )


FetchPayload = Callable[[], Awaitable[Any]]


async def _fetch_payload(
    *,
    url: str,
    api_key: str,
    session: aiohttp.ClientSession | None = None,
) -> Any:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    # `key` keeps compatibility with older New API releases whose token-log
    # endpoint predates Authorization middleware.  New releases use the
    # header; aiohttp URL-encodes the query value and never logs it here.
    params = {"key": api_key} if api_key else None
    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession(
            trust_env=True,
            timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
        )
    try:
        assert session is not None
        async with session.get(
            url,
            headers=headers,
            params=params,
            ssl=AIOHTTP_CLIENT_SESSION_SSL,
        ) as response:
            if response.status == 429:
                raise _NewAPIRateLimited(
                    _retry_after_seconds(response.headers.get("Retry-After"))
                )
            if response.status >= 400:
                return None
            try:
                return await response.json(content_type=None)
            except (TypeError, ValueError, json.JSONDecodeError):
                return None
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return None
    finally:
        if owns_session and session is not None:
            await session.close()


class NewAPIBillingResolver:
    """Poll and coalesce New API log lookups.

    The in-flight map makes simultaneous stream-finalization paths share one
    request.  Successful records are briefly cached so a duplicate relay
    callback cannot issue another potentially expensive log query; database
    idempotency remains the final source of truth.
    """

    def __init__(
        self,
        *,
        poll_delays: Iterable[float] | None = None,
        cache_ttl_seconds: float | None = None,
        max_cache_entries: int = _DEFAULT_MAX_CACHE_ENTRIES,
        fetcher: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        self.poll_delays = tuple(
            max(0.0, float(value)) for value in (poll_delays or _poll_delays())
        ) or _DEFAULT_POLL_DELAYS_SECONDS
        self.cache_ttl_seconds = (
            _env_float("WANGLAB_NEW_API_BILLING_CACHE_TTL", _DEFAULT_CACHE_TTL_SECONDS)
            if cache_ttl_seconds is None
            else max(0.0, float(cache_ttl_seconds))
        )
        self.max_cache_entries = max(1, int(max_cache_entries))
        self.fetcher = fetcher
        self._inflight: dict[tuple[str, str, str], asyncio.Task[Optional[NewAPIBillingRecord]]] = {}
        # A reconciliation pass usually has many receipts for one relay
        # endpoint.  Keep one in-flight token-log fetch per endpoint/key so a
        # batch cannot stampede New API with one request per receipt.
        self._batch_inflight: dict[tuple[str, str], asyncio.Task[Any]] = {}
        self._cache: dict[tuple[str, str, str], tuple[float, NewAPIBillingRecord]] = {}
        # New API rate-limits the token-log endpoint independently from model
        # traffic.  Remember the server's Retry-After per endpoint/key so a
        # busy reconciliation loop does not turn one 429 into a request storm.
        self._rate_limit_until: dict[tuple[str, str], float] = {}
        self._lock = asyncio.Lock()

    async def _rate_limited(self, base_url: str, api_key: str) -> bool:
        key = (normalize_new_api_base_url(base_url), str(api_key or ""))
        now = time.monotonic()
        async with self._lock:
            until = self._rate_limit_until.get(key, 0.0)
            if until <= now:
                self._rate_limit_until.pop(key, None)
                return False
            return True

    async def _set_rate_limit(
        self,
        base_url: str,
        api_key: str,
        retry_after: float | None,
    ) -> None:
        key = (normalize_new_api_base_url(base_url), str(api_key or ""))
        delay = (
            _retry_after_seconds(retry_after)
            if retry_after is not None
            else _DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
        )
        async with self._lock:
            self._rate_limit_until[key] = max(
                self._rate_limit_until.get(key, 0.0), time.monotonic() + delay
            )

    async def _clear_inflight(
        self,
        key: tuple[str, str, str],
        task: asyncio.Task[Optional[NewAPIBillingRecord]],
    ) -> None:
        async with self._lock:
            if self._inflight.get(key) is task:
                self._inflight.pop(key, None)

    def _on_task_done(
        self,
        key: tuple[str, str, str],
        task: asyncio.Task[Optional[NewAPIBillingRecord]],
    ) -> None:
        """Remove a completed task even when every waiter disconnects."""

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._clear_inflight(key, task))

    @staticmethod
    def _key(base_url: str, api_key: str, request_id: str) -> tuple[str, str, str]:
        # Keep secrets out of logs and make equivalent URL spellings coalesce.
        return (normalize_new_api_base_url(base_url), str(api_key or ""), str(request_id).strip())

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
        now = time.monotonic()
        async with self._lock:
            cached = self._cache.get(key)
            if cached and now - cached[0] <= self.cache_ttl_seconds:
                return cached[1]
            if cached:
                self._cache.pop(key, None)
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.create_task(
                    self._lookup_uncached(
                        root,
                        str(api_key or ""),
                        target,
                        session=session,
                    )
                )
                self._inflight[key] = task
                task.add_done_callback(
                    lambda completed, _key=key: self._on_task_done(_key, completed)
                )
        try:
            # A cancelled HTTP request (for example, a client disconnect while
            # a stream is finalizing) must not cancel the shared lookup for
            # other finalizers waiting on the same request ID.
            record = await asyncio.shield(task)
            if record is not None:
                async with self._lock:
                    self._cache[key] = (time.monotonic(), record)
                    if len(self._cache) > self.max_cache_entries:
                        oldest = min(self._cache, key=lambda item: self._cache[item][0])
                        self._cache.pop(oldest, None)
            return record
        finally:
            if task.done():
                async with self._lock:
                    if self._inflight.get(key) is task:
                        self._inflight.pop(key, None)

    async def _lookup_uncached(
        self,
        base_url: str,
        api_key: str,
        request_id: str,
        *,
        session: aiohttp.ClientSession | None,
    ) -> Optional[NewAPIBillingRecord]:
        url = new_api_log_url(base_url)
        billing_session: aiohttp.ClientSession | None = None
        if self.fetcher is None:
            # Do not couple authoritative billing to the upstream model
            # session.  A browser disconnect closes that session while this
            # shielded, coalesced task must be allowed to finish.
            billing_session = aiohttp.ClientSession(
                trust_env=True,
                timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            )
        try:
            if await self._rate_limited(base_url, api_key):
                return None
            for delay in self.poll_delays:
                if delay:
                    await asyncio.sleep(delay)
                if await self._rate_limited(base_url, api_key):
                    return None
                if self.fetcher is not None:
                    try:
                        payload = await self.fetcher(
                            url=url,
                            api_key=api_key,
                            session=session,
                        )
                    except _NewAPIRateLimited as error:
                        await self._set_rate_limit(
                            base_url, api_key, error.retry_after
                        )
                        return None
                    except Exception:
                        log.exception("New API billing fetcher failed")
                        payload = None
                else:
                    try:
                        payload = await _fetch_payload(
                            url=url,
                            api_key=api_key,
                            session=billing_session,
                        )
                    except _NewAPIRateLimited as error:
                        await self._set_rate_limit(
                            base_url, api_key, error.retry_after
                        )
                        return None
                selected = select_new_api_log(payload, request_id)
                if selected is not None:
                    return NewAPIBillingRecord.from_log(request_id, selected)
            return None
        finally:
            if billing_session is not None:
                await billing_session.close()

    async def _fetch_batch_payload(
        self,
        base_url: str,
        api_key: str,
        *,
        session: aiohttp.ClientSession | None,
    ) -> Any:
        """Fetch one complete token-log page for a group of receipts."""

        url = new_api_log_url(base_url)
        billing_session: aiohttp.ClientSession | None = None
        if self.fetcher is None:
            # The provider response session may be closed as soon as the
            # browser disconnects.  Batch reconciliation owns its own client
            # session for the same reason as the single-request resolver.
            billing_session = aiohttp.ClientSession(
                trust_env=True,
                timeout=aiohttp.ClientTimeout(total=AIOHTTP_CLIENT_TIMEOUT),
            )
        try:
            if await self._rate_limited(base_url, api_key):
                return None
            if self.fetcher is not None:
                try:
                    return await self.fetcher(
                        url=url,
                        api_key=api_key,
                        session=session,
                    )
                except _NewAPIRateLimited as error:
                    await self._set_rate_limit(base_url, api_key, error.retry_after)
                    return None
                except Exception:
                    log.exception("New API batch billing fetcher failed")
                    return None
            try:
                return await _fetch_payload(
                    url=url,
                    api_key=api_key,
                    session=billing_session,
                )
            except _NewAPIRateLimited as error:
                await self._set_rate_limit(base_url, api_key, error.retry_after)
                return None
        finally:
            if billing_session is not None:
                await billing_session.close()

    async def lookup_many(
        self,
        *,
        base_url: str,
        api_key: str,
        request_ids: Iterable[str],
        session: aiohttp.ClientSession | None = None,
    ) -> dict[str, NewAPIBillingRecord]:
        """Resolve many request ids with one token-log fetch.

        This intentionally performs one fetch rather than polling.  The
        durable reconciliation loop calls it again on the next pass when New
        API has not committed a consume row yet.  That keeps response latency
        independent of accounting-log propagation and avoids 429 bursts.
        """

        root = normalize_new_api_base_url(base_url)
        targets = {
            str(value or "").strip()
            for value in request_ids
            if str(value or "").strip()
        }
        if not root or not targets:
            return {}

        now = time.monotonic()
        result: dict[str, NewAPIBillingRecord] = {}
        missing: set[str] = set()
        async with self._lock:
            for target in targets:
                key = self._key(root, api_key, target)
                cached = self._cache.get(key)
                if cached and now - cached[0] <= self.cache_ttl_seconds:
                    result[target] = cached[1]
                else:
                    if cached:
                        self._cache.pop(key, None)
                    missing.add(target)

            if not missing:
                return result

            endpoint_key = (root, str(api_key or ""))
            task = self._batch_inflight.get(endpoint_key)
            if task is None:
                task = asyncio.create_task(
                    self._fetch_batch_payload(root, str(api_key or ""), session=session)
                )
                self._batch_inflight[endpoint_key] = task

        try:
            payload = await asyncio.shield(task)
        finally:
            if task.done():
                async with self._lock:
                    if self._batch_inflight.get(endpoint_key) is task:
                        self._batch_inflight.pop(endpoint_key, None)

        for target in missing:
            selected = select_new_api_log(payload, target)
            if selected is None:
                continue
            record = NewAPIBillingRecord.from_log(target, selected)
            result[target] = record
            async with self._lock:
                self._cache[self._key(root, api_key, target)] = (
                    time.monotonic(),
                    record,
                )
                if len(self._cache) > self.max_cache_entries:
                    oldest = min(self._cache, key=lambda item: self._cache[item][0])
                    self._cache.pop(oldest, None)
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
    """Fetch and match a group of New API receipts in one request."""

    return await _DEFAULT_RESOLVER.lookup_many(
        base_url=base_url,
        api_key=api_key,
        request_ids=request_ids,
        session=session,
    )
