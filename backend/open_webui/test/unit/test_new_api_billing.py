import asyncio
from contextlib import suppress

import pytest

from open_webui.utils.new_api_billing import (
    NewAPIBillingResolver,
    _NewAPIRateLimited,
    log_matches_request_id,
    mark_new_api_billing_pending,
    new_api_endpoint_identity,
    new_api_log_usage,
    new_api_log_url,
    normalize_new_api_base_url,
    resolve_new_api_usage,
    select_new_api_log,
)
from open_webui.utils.credit.models import CompletionUsage
from open_webui.utils.credit.usage import CreditDeduct


def test_base_url_removes_only_terminal_v1_segment():
    assert normalize_new_api_base_url("http://new-api:3000/v1/") == "http://new-api:3000"
    assert (
        normalize_new_api_base_url("https://gateway.example/openai/v1")
        == "https://gateway.example/openai"
    )


def test_endpoint_identity_drops_url_credentials_before_persisting():
    assert (
        new_api_endpoint_identity("https://user:secret@gateway.example/v1?tenant=x")
        == "https://gateway.example"
    )


def test_log_url_does_not_append_after_a_provider_query():
    assert (
        new_api_log_url("https://gateway.example/openai/v1/?tenant=candidate")
        == "https://gateway.example/openai/api/log/token"
    )


def test_request_id_matching_is_structured_and_exact():
    assert log_matches_request_id({"request_id": "req-7"}, "req-7")
    assert not log_matches_request_id({"request_id": "req-70"}, "req-7")
    assert not log_matches_request_id(
        {"other": '{"message":"request_id=req-7"}'}, "req-7"
    )
    assert log_matches_request_id(
        {"other": '{"upstream_request_id":"req-7"}'}, "req-7"
    )


def test_select_prefers_consume_log_and_preserves_raw_quota():
    payload = {
        "success": True,
        "data": [
            {
                "id": 2,
                "type": 5,
                "request_id": "req-7",
                "quota": 999,
                "created_at": 20,
            },
            {
                "id": 1,
                "type": 2,
                "request_id": "req-7",
                "quota": 123,
                "prompt_tokens": 20,
                "completion_tokens": 4,
                "other": '{"cache_tokens": 5}',
                "created_at": 10,
            },
        ],
    }
    selected = select_new_api_log(payload, "req-7")
    assert selected["quota"] == 123
    usage = new_api_log_usage(selected)
    assert usage["uncached_input_tokens"] == 15
    assert usage["cache_read_tokens"] == 5
    assert usage["new_api_quota"] == 123
    assert usage["total_cost"] == 123 / 500000
    assert "total_tokens" not in usage


def test_pending_marker_does_not_invent_or_discard_provider_cost():
    pending = mark_new_api_billing_pending(
        {"prompt_tokens": 4, "completion_tokens": 2, "total_cost": "0.25"},
        "req-7",
    )
    assert pending["new_api_billing_pending"] is True
    assert pending["new_api_request_id"] == "req-7"
    assert pending["total_cost"] == "0.25"


def test_new_api_log_usage_accepts_camel_case_and_nested_other_fields():
    usage = new_api_log_usage(
        {
            "request_id": "req-gemini",
            "other": {
                "promptTokenCount": 50,
                "candidatesTokenCount": 10,
                "cachedContentTokenCount": 30,
                "thoughtsTokenCount": 5,
                "token_count": 65,
                "quota": "1250",
            },
        }
    )

    assert usage["prompt_tokens"] == 50
    assert usage["completion_tokens"] == 10
    assert usage["uncached_input_tokens"] == 20
    assert usage["cache_read_tokens"] == 30
    assert usage["reasoning_tokens"] == 5
    assert usage["total_tokens"] == 65
    assert usage["new_api_quota"] == 1250
    assert usage["total_cost"] == 1250 / 500000


def test_new_api_log_usage_accepts_dsh_native_disjoint_buckets():
    usage = new_api_log_usage(
        {
            "request_id": "req-dsh",
            "quota": 500,
            "other": {
                "inputTokens": 11,
                "cacheReadTokens": 7,
                "cacheWriteTokens": 3,
                "outputTokens": 5,
                "reasoningTokens": 2,
                "totalTokens": 26,
            },
        }
    )

    assert usage["uncached_input_tokens"] == 11
    assert usage["cache_read_tokens"] == 7
    assert usage["cache_write_tokens"] == 3
    assert usage["input_tokens"] == 21
    assert usage["prompt_tokens"] == 21
    assert usage["output_tokens"] == 5
    assert usage["reasoning_tokens"] == 2
    assert usage["total_tokens"] == 26


def test_new_api_log_usage_reads_nested_dsh_usage_container():
    usage = new_api_log_usage(
        {
            "request_id": "req-dsh-nested",
            "other": {
                "usage": {
                    "inputTokens": 13,
                    "cacheReadTokens": 8,
                    "cacheWriteTokens": 2,
                    "outputTokens": 7,
                    "reasoningTokens": 3,
                    "totalTokens": 30,
                    "totalCost": "0.0042",
                }
            },
            "quota": 2100,
        }
    )

    assert usage["uncached_input_tokens"] == 13
    assert usage["cache_read_tokens"] == 8
    assert usage["cache_write_tokens"] == 2
    assert usage["input_tokens"] == 23
    assert usage["output_tokens"] == 7
    assert usage["reasoning_tokens"] == 3
    assert usage["total_tokens"] == 30
    # The top-level quota remains the authoritative monetary value.
    assert usage["total_cost"] == 2100 / 500000


def test_new_api_log_usage_reads_nested_gemini_usage_metadata():
    usage = new_api_log_usage(
        {
            "request_id": "req-gemini-nested",
            "other": {
                "usageMetadata": {
                    "promptTokenCount": 40,
                    "cachedContentTokenCount": 12,
                    "candidatesTokenCount": 9,
                    "thoughtsTokenCount": 4,
                    "totalTokenCount": 53,
                    "quota": 900,
                }
            },
        }
    )

    assert usage["uncached_input_tokens"] == 28
    assert usage["cache_read_tokens"] == 12
    assert usage["output_tokens"] == 9
    assert usage["reasoning_tokens"] == 4
    assert usage["total_tokens"] == 53
    assert usage["new_api_quota"] == 900


def test_new_api_log_usage_accepts_anthropic_cache_aliases():
    usage = new_api_log_usage(
        {
            "request_id": "req-anthropic",
            "input_tokens": 100,
            "output_tokens": 12,
            "cache_read_input_tokens": 70,
            "cache_creation_input_tokens": 10,
            "quota": 500,
        }
    )

    assert usage["prompt_tokens"] == 100
    assert usage["completion_tokens"] == 12
    assert usage["uncached_input_tokens"] == 30
    assert usage["cache_read_tokens"] == 70
    assert usage["cache_write_tokens"] == 10


def test_pending_new_api_does_not_create_zero_credit_log(monkeypatch):
    credit_deduct = object.__new__(CreditDeduct)
    credit_deduct.is_error = False
    credit_deduct.idempotency_key = "provider:req-pending"
    credit_deduct.usage = CompletionUsage.model_validate(
        {
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "new_api_request_id": "req-pending",
            "new_api_billing_source": "new_api",
            "new_api_billing_pending": True,
        }
    )

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("pending usage must not write a zero credit log")

    monkeypatch.setattr("open_webui.utils.credit.usage.Credits.add_credit_by_user_id_once", fail_if_called)
    assert credit_deduct.__exit__(None, None, None) is None


def test_authoritative_new_api_without_cost_never_falls_back_to_local_price():
    credit_deduct = object.__new__(CreditDeduct)
    credit_deduct.is_error = False
    credit_deduct.empty_no_cost = False
    credit_deduct.is_official_usage = True
    credit_deduct._request_unit_price = 10
    credit_deduct._prompt_unit_price = 10
    credit_deduct._completion_unit_price = 10
    credit_deduct.usage = CompletionUsage.model_validate(
        {
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "new_api_request_id": "req-no-cost",
            "new_api_billing_source": "new_api",
        }
    )

    assert credit_deduct.total_price == 0


def test_authoritative_new_api_without_cost_ignores_minimum_charge(monkeypatch):
    credit_deduct = object.__new__(CreditDeduct)
    credit_deduct.is_error = False
    credit_deduct.empty_no_cost = False
    credit_deduct.is_official_usage = True
    credit_deduct._request_unit_price = 10
    credit_deduct._prompt_unit_price = 10
    credit_deduct._completion_unit_price = 10
    credit_deduct.usage = CompletionUsage.model_validate(
        {
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "new_api_request_id": "req-no-cost-minimum",
            "new_api_billing_source": "new_api",
        }
    )
    monkeypatch.setattr(
        "open_webui.utils.credit.usage.USAGE_CALCULATE_MINIMUM_COST.value",
        "0.25",
    )

    assert credit_deduct.total_price == 0


def test_non_finite_new_api_quota_is_not_billed():
    usage = new_api_log_usage(
        {"request_id": "req-nan", "quota": float("nan"), "prompt_tokens": 1}
    )

    assert "new_api_quota" not in usage
    assert "total_cost" not in usage


@pytest.mark.asyncio
async def test_resolve_marks_missing_log_pending_without_local_estimate(monkeypatch):
    async def missing(**_kwargs):
        return None

    monkeypatch.setattr("open_webui.utils.new_api_billing.lookup_new_api_billing", missing)
    usage, record = await resolve_new_api_usage(
        {"prompt_tokens": 4, "completion_tokens": 2, "total_cost": "0.25"},
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-missing",
    )
    assert record is None
    assert usage["new_api_billing_pending"] is True
    assert usage["total_cost"] == "0.25"


@pytest.mark.asyncio
async def test_resolver_polls_and_coalesces_concurrent_lookups():
    calls = []

    async def fetcher(**kwargs):
        calls.append(kwargs)
        await asyncio.sleep(0)
        if len(calls) == 1:
            return {"success": True, "data": []}
        return {
            "success": True,
            "data": [
                {
                    "type": 2,
                    "request_id": "req-7",
                    "quota": 42,
                    "prompt_tokens": 3,
                    "completion_tokens": 2,
                }
            ],
        }

    resolver = NewAPIBillingResolver(
        poll_delays=(0, 0),
        cache_ttl_seconds=60,
        fetcher=fetcher,
    )
    first, second = await asyncio.gather(
        resolver.lookup(
            base_url="http://new-api:3000/v1",
            api_key="sk-candidate",
            request_id="req-7",
        ),
        resolver.lookup(
            base_url="http://new-api:3000/v1/",
            api_key="sk-candidate",
            request_id="req-7",
        ),
    )
    assert first is second
    assert first.cost["new_api_quota"] == 42
    assert len(calls) == 2

    # A completed record is cached, so a duplicate relay finalizer does not
    # issue another HTTP request.
    cached = await resolver.lookup(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-7",
    )
    assert cached is first
    assert len(calls) == 2
    assert calls[0]["url"] == "http://new-api:3000/api/log/token"


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_cancel_shared_lookup():
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def fetcher(**_kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return {
            "success": True,
            "data": [{"type": 2, "request_id": "req-cancel", "quota": 7}],
        }

    resolver = NewAPIBillingResolver(poll_delays=(0,), fetcher=fetcher)
    first = asyncio.create_task(
        resolver.lookup(
            base_url="http://new-api:3000/v1",
            api_key="sk-candidate",
            request_id="req-cancel",
        )
    )
    await started.wait()
    first.cancel()
    with suppress(asyncio.CancelledError):
        await first

    second = asyncio.create_task(
        resolver.lookup(
            base_url="http://new-api:3000/v1/",
            api_key="sk-candidate",
            request_id="req-cancel",
        )
    )
    release.set()
    record = await second
    assert record is not None
    assert record.cost["new_api_quota"] == 7
    assert calls == 1


@pytest.mark.asyncio
async def test_missing_log_returns_none_without_synthesizing_billing():
    async def fetcher(**_kwargs):
        return {"success": True, "data": [{"request_id": "other", "quota": 1}]}

    resolver = NewAPIBillingResolver(poll_delays=(0, 0), fetcher=fetcher)
    result = await resolver.lookup(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-missing",
    )
    assert result is None


@pytest.mark.asyncio
async def test_batch_lookup_fetches_one_page_for_many_receipts():
    calls = []

    async def fetcher(**kwargs):
        calls.append(kwargs)
        return {
            "success": True,
            "data": [
                {"type": 2, "request_id": "req-a", "quota": 10},
                {"type": 2, "request_id": "req-b", "quota": 20},
            ],
        }

    resolver = NewAPIBillingResolver(fetcher=fetcher, poll_delays=(0,))
    records = await resolver.lookup_many(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_ids=["req-a", "req-b"],
    )

    assert set(records) == {"req-a", "req-b"}
    assert records["req-a"].cost["new_api_quota"] == 10
    assert records["req-b"].cost["new_api_quota"] == 20
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_resolver_honors_endpoint_rate_limit_cooldown():
    calls = 0

    async def fetcher(**_kwargs):
        nonlocal calls
        calls += 1
        raise _NewAPIRateLimited(60)

    resolver = NewAPIBillingResolver(fetcher=fetcher, poll_delays=(0, 0))
    first = await resolver.lookup(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-rate-limited-1",
    )
    second = await resolver.lookup(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-rate-limited-2",
    )

    assert first is None
    assert second is None
    assert calls == 1
