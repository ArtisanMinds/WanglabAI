import asyncio
import threading
from contextlib import suppress
from decimal import Decimal

import pytest

from open_webui.utils.new_api_billing import (
    NewAPIBillingResolver,
    NewAPIBillingRecord,
    authoritative_new_api_cost,
    new_api_billed_cost,
    log_matches_request_id,
    mark_new_api_billing_pending,
    merge_new_api_billing_record,
    new_api_endpoint_identity,
    new_api_log_url,
    new_api_log_usage,
    normalize_new_api_base_url,
    resolve_new_api_usage,
    select_new_api_log,
    select_new_api_logs,
)
from open_webui.utils.credit.models import CompletionUsage
from open_webui.utils.credit.usage import CreditDeduct

@pytest.fixture(autouse=True)
def billing_catalog(monkeypatch):
    from open_webui.utils import new_api_billing
    monkeypatch.setattr(new_api_billing, 'billing_model_metadata', lambda _id, **_kwargs: None)
    from open_webui.utils.billing_settings import BillingSettings
    # for_group already applies initial multipliers; aliases in that fallback
    # table are intentionally not a valid administrator groups document.
    monkeypatch.setattr(new_api_billing, 'load_billing_settings', lambda: (BillingSettings(default_multiplier='1.05'), 1))



def test_new_api_missing_reasoning_is_not_a_reported_zero():
    usage = new_api_log_usage({"prompt_tokens": 20, "completion_tokens": 4, "total_tokens": 24})
    assert "reasoning_tokens" not in usage
    assert usage["total_tokens"] == 24
    reported = new_api_log_usage({"prompt_tokens": 20, "completion_tokens": 4,
                                  "completion_tokens_details": {"reasoning_tokens": 0}})
    assert reported["reasoning_tokens"] == 0


@pytest.mark.parametrize("reasoning", [None, -1, 1.5, True, "invalid"])
def test_new_api_invalid_reasoning_does_not_invent_zero(reasoning):
    usage = new_api_log_usage({"prompt_tokens": 20, "completion_tokens": 4,
                               "completion_tokens_details": {"reasoning_tokens": reasoning}})
    assert "reasoning_tokens" not in usage
    assert usage["output_tokens"] == 4


@pytest.mark.parametrize("model,expected", [
    ("claude-sonnet-5-5", "0.4375"), ("claude-opus-5", "0.4375"),
    ("gemini-4-argon", "0.3125"), ("gemini-3.8-flash", "0.3125"),
    ("gpt-image-2.6-flare", "0.25"), ("nano-banana-2.1", "0.25"),
    ("gpt-6-sol", "0.2625"), ("gpt-6.1-sol", "0.2625"), ("deepseek-flash", "0.2625"),
    ("gpt-image-2.5", "0.25"), ("gpt-image-2.5-flare", "0.25"),
    ("gpt-image-2.5-sunburst", "0.25"), ("nano-banana-2", "0.25"),
    ("nano-banana-pro", "0.25"), ("grok-image", "0.25"),
    ("openai/gpt-image-2.5", "0.25"),
])
def test_new_receipts_bill_once_with_image_exemption(model, expected):
    record = NewAPIBillingRecord.from_log("receipt", {
        "request_id": "receipt", "quota": 125000, "model_name": model,
        "prompt_tokens": 10, "completion_tokens": 1,
    })
    merged = merge_new_api_billing_record(record.usage, record)
    assert record.usage["new_api_quota"] == 125000
    assert new_api_billed_cost(merged) == Decimal(expected)
    assert new_api_billed_cost(record.cost) == Decimal(expected)
    assert merged["total_price"] == float(expected)
    assert authoritative_new_api_cost(record.cost) == record.cost
    deduct = object.__new__(CreditDeduct)
    deduct.usage = CompletionUsage.model_validate(merged)
    assert deduct.total_price == Decimal(expected)
    assert deduct.usage_with_cost["total_price"] == float(expected)


def test_historical_receipts_keep_original_amount_and_invalid_multipliers_are_rejected():
    receipt = {
        "new_api_request_id": "original", "new_api_billing_source": "new_api",
        "new_api_quota": 125000, "total_price": 999,
    }
    assert authoritative_new_api_cost(receipt)["total_price"] == 0.25
    assert new_api_billed_cost(receipt) == Decimal("0.25")
    for multiplier in (0, -1, True, "nan", "inf"):
        assert authoritative_new_api_cost({**receipt, "new_api_billing_multiplier": multiplier}) == {}
    pending = mark_new_api_billing_pending({**receipt, "new_api_billing_multiplier": "1.05"}, "original")
    assert "new_api_billing_multiplier" not in pending


def test_settled_buckets_do_not_retain_stale_provider_totals():
    record = NewAPIBillingRecord.from_log("receipt", {
        "request_id": "receipt", "quota": 100, "prompt_tokens": 10, "completion_tokens": 2,
    })
    merged = merge_new_api_billing_record({
        "input_tokens": 9000, "output_tokens": 8000, "total_tokens": 17000, "totalTokens": 17000,
    }, record)
    assert merged["input_tokens"] == 10
    assert merged["output_tokens"] == 2
    assert "total_tokens" not in merged
    assert "totalTokens" not in merged


def test_base_url_removes_only_terminal_v1_segment():
    assert (
        normalize_new_api_base_url("http://new-api:3000/v1/") == "http://new-api:3000"
    )
    assert (
        normalize_new_api_base_url("https://gateway.example/openai/v1")
        == "https://gateway.example/openai"
    )


def test_endpoint_identity_drops_url_credentials_before_persisting():
    assert (
        new_api_endpoint_identity("https://user:secret@gateway.example/v1?tenant=x")
        == "https://gateway.example"
    )


def test_token_log_url_uses_official_endpoint_and_drops_provider_query():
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
    assert log_matches_request_id({"other": '{"upstream_request_id":"req-7"}'}, "req-7")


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
    assert usage["total_cost"] == 0.000246
    assert "total_tokens" not in usage


def test_select_rejects_non_consume_log_even_with_exact_id_and_quota():
    assert (
        select_new_api_log(
            {
                "data": [
                    {
                        "type": 5,
                        "request_id": "req-not-consume",
                        "quota": 500000,
                    }
                ]
            },
            "req-not-consume",
        )
        is None
    )


def test_pending_marker_discards_unverified_provider_cost():
    pending = mark_new_api_billing_pending(
        {"prompt_tokens": 4, "completion_tokens": 2, "total_cost": "0.25"},
        "req-7",
    )
    assert pending["new_api_billing_pending"] is True
    assert pending["new_api_request_id"] == "req-7"
    assert "total_cost" not in pending


def test_new_api_log_usage_accepts_camel_case_and_nested_other_fields():
    usage = new_api_log_usage(
        {
            "request_id": "req-gemini",
            "quota": "1250",
            "other": {
                "promptTokenCount": 50,
                "candidatesTokenCount": 10,
                "cachedContentTokenCount": 30,
                "thoughtsTokenCount": 5,
                "token_count": 65,
            },
        }
    )

    assert usage["prompt_tokens"] == 50
    assert usage["completion_tokens"] == 15
    assert usage["uncached_input_tokens"] == 20
    assert usage["cache_read_tokens"] == 30
    assert usage["reasoning_tokens"] == 5
    assert usage["total_tokens"] == 65
    assert sum(usage[key] for key in ("uncached_input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")) == 65
    assert usage["new_api_quota"] == 1250
    assert usage["total_cost"] == 0.0025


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
    assert usage["total_cost"] == 0.0042


def test_new_api_log_usage_reads_nested_gemini_usage_metadata():
    usage = new_api_log_usage(
        {
            "request_id": "req-gemini-nested",
            "quota": 900,
            "other": {
                "usageMetadata": {
                    "promptTokenCount": 40,
                    "cachedContentTokenCount": 12,
                    "candidatesTokenCount": 9,
                    "thoughtsTokenCount": 4,
                    "totalTokenCount": 53,
                }
            },
        }
    )

    assert usage["uncached_input_tokens"] == 28
    assert usage["cache_read_tokens"] == 12
    assert usage["output_tokens"] == 13
    assert usage["reasoning_tokens"] == 4
    assert usage["total_tokens"] == 53
    assert sum(usage[key] for key in ("uncached_input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")) == 53
    assert usage["new_api_quota"] == 900


def test_new_api_gemini_inclusive_completion_does_not_add_thoughts_again():
    usage = new_api_log_usage({"prompt_tokens": 40, "completion_tokens": 13, "other": {
        "usageMetadata": {"candidatesTokenCount": 9, "thoughtsTokenCount": 4}}})
    assert usage["output_tokens"] == 13
    assert usage["reasoning_tokens"] == 4


def test_new_api_log_usage_accepts_cache_creation_alias_in_inclusive_logs():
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
    assert usage["uncached_input_tokens"] == 20
    assert usage["cache_read_tokens"] == 70
    assert usage["cache_write_tokens"] == 10


@pytest.mark.parametrize("semantic", [
    {"usage_semantic": "anthropic"},
    {"claude": True},
])
def test_new_api_anthropic_log_keeps_prompt_separate_from_both_cache_buckets(semantic):
    usage = new_api_log_usage({
        "request_id": "req-anthropic-semantic",
        "model_name": "deepseek-flash",
        "prompt_tokens": 2,
        "completion_tokens": 72,
        "quota": 5000,
        "other": {
            **semantic, "cache_tokens": 201873,
            "cache_write_tokens": 5160, "cache_creation_tokens": 5160,
            "cache_creation_tokens_5m": 5160,
        },
    })
    assert usage["uncached_input_tokens"] == 2
    assert usage["cache_read_tokens"] == 201873
    assert usage["cache_write_tokens"] == 5160
    assert usage["input_tokens"] == 207035
    assert usage["output_tokens"] == 72
    assert usage["total_cost"] == 0.01
    assert "total_tokens" not in usage


def test_new_api_explicit_openai_semantic_overrides_legacy_claude_flag():
    usage = new_api_log_usage({
        "prompt_tokens": 115, "completion_tokens": 7,
        "other": {
            "claude": True, "usage_semantic": "openai",
            "cache_tokens": 80, "cache_write_tokens": 10,
        },
    })
    assert usage["uncached_input_tokens"] == 25
    assert usage["input_tokens"] == 115


@pytest.mark.parametrize("input_key,output_key,details_key", [
    ("prompt_tokens", "completion_tokens", "prompt_tokens_details"),
    ("input_tokens", "output_tokens", "input_tokens_details"),
])
def test_new_api_log_reads_nested_cache_write_details(input_key, output_key, details_key):
    usage = new_api_log_usage({
        "other": {"usage": {
            input_key: 115, output_key: 7,
            details_key: {"cached_tokens": 80, "cache_write_tokens": 10},
        }},
    })
    assert usage["uncached_input_tokens"] == 25
    assert usage["cache_read_tokens"] == 80
    assert usage["cache_write_tokens"] == 10
    assert usage["input_tokens"] == 115
    assert usage["output_tokens"] == 7


def test_new_api_log_prefers_reported_total_input_over_legacy_prompt_count():
    usage = new_api_log_usage({
        "prompt_tokens": 25, "completion_tokens": 7,
        "other": {"input_tokens_total": 115, "cache_tokens": 80, "cache_write_tokens": 10},
    })
    assert usage["uncached_input_tokens"] == 25
    assert usage["input_tokens"] == 115


def test_new_api_log_sums_split_cache_creation_only_when_total_is_absent():
    receipt = {
        "prompt_tokens": 2, "completion_tokens": 7,
        "other": {
            "usage_semantic": "anthropic",
            "cache_creation_tokens_5m": 8, "cache_creation_tokens_1h": 2,
        },
    }
    assert new_api_log_usage(receipt)["cache_write_tokens"] == 10
    receipt["other"]["cache_write_tokens"] = 0
    assert new_api_log_usage(receipt)["cache_write_tokens"] == 0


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

    monkeypatch.setattr(
        "open_webui.utils.credit.usage.Credits.add_credit_by_user_id_once",
        fail_if_called,
    )
    assert credit_deduct.__exit__(None, None, None) is None


@pytest.mark.asyncio
async def test_late_receipt_lookup_reuses_the_exact_request_id(monkeypatch):
    from open_webui.utils import new_api_billing

    calls = []
    record = NewAPIBillingRecord.from_log('req-late', {
        'request_id': 'req-late', 'quota': 125000, 'model_name': 'deepseek-flash',
    })

    async def lookup(**kwargs):
        calls.append(kwargs['request_id'])
        return record if len(calls) == 2 else None

    async def no_wait(_delay):
        return

    monkeypatch.setattr(new_api_billing, 'lookup_new_api_billing', lookup)
    monkeypatch.setattr(new_api_billing.asyncio, 'sleep', no_wait)
    usage, settled = await resolve_new_api_usage({}, base_url='https://gateway.example', api_key='fixture',
                                                request_id='req-late', wait_for_receipt=True)

    assert calls == ['req-late', 'req-late']
    assert settled is record and new_api_billed_cost(usage) == Decimal('0.2625')


def test_authoritative_new_api_without_cost_never_falls_back_to_local_price():
    credit_deduct = object.__new__(CreditDeduct)
    credit_deduct.is_error = False
    credit_deduct.usage = CompletionUsage.model_validate(
        {
            "prompt_tokens": 4,
            "completion_tokens": 2,
            "new_api_request_id": "req-no-cost",
            "new_api_billing_source": "new_api",
        }
    )

    assert credit_deduct.total_price == 0


def test_non_finite_new_api_quota_is_not_billed():
    usage = new_api_log_usage(
        {"request_id": "req-nan", "quota": float("nan"), "prompt_tokens": 1}
    )

    assert "new_api_quota" not in usage
    assert "total_cost" not in usage


def test_nested_or_provider_cost_is_never_billing_authority():
    usage = new_api_log_usage(
        {
            "request_id": "req-untrusted-cost",
            "other": {
                "quota": 500000,
                "cost": 4,
                "total_cost": 5,
                "total_price": 6,
            },
        }
    )

    assert "new_api_quota" not in usage
    assert "cost" not in usage
    assert "total_cost" not in usage
    assert "total_price" not in usage


@pytest.mark.asyncio
async def test_resolve_marks_missing_log_pending_without_local_estimate(monkeypatch):
    async def missing(**_kwargs):
        return None

    monkeypatch.setattr(
        "open_webui.utils.new_api_billing.lookup_new_api_billing", missing
    )
    usage, record = await resolve_new_api_usage(
        {"prompt_tokens": 4, "completion_tokens": 2, "total_cost": "0.25"},
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-missing",
    )
    assert record is None
    assert usage["new_api_billing_pending"] is True
    assert "total_cost" not in usage


@pytest.mark.asyncio
async def test_resolve_keeps_consume_log_without_top_level_quota_pending(monkeypatch):
    async def missing_quota(**_kwargs):
        from open_webui.utils.new_api_billing import NewAPIBillingRecord

        return NewAPIBillingRecord.from_log(
            "req-no-quota",
            {
                "type": 2,
                "request_id": "req-no-quota",
                "prompt_tokens": 4,
                "completion_tokens": 2,
                "other": {"total_cost": 999, "quota": 500000},
            },
        )

    monkeypatch.setattr(
        "open_webui.utils.new_api_billing.lookup_new_api_billing", missing_quota
    )
    usage, record = await resolve_new_api_usage(
        {
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "new_api_quota": 500000,
            "total_price": 123,
        },
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-no-quota",
    )

    assert record is not None
    assert usage["new_api_billing_pending"] is True
    assert usage["new_api_request_id"] == "req-no-quota"
    assert usage["prompt_tokens"] == 4
    assert "new_api_quota" not in usage
    assert "total_cost" not in usage
    assert "total_price" not in usage


@pytest.mark.asyncio
async def test_resolver_coalesces_concurrent_exact_lookups():
    calls = []

    async def fetcher(**kwargs):
        calls.append(kwargs)
        await asyncio.sleep(0)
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
    assert first == second
    assert first.cost["new_api_quota"] == 42
    assert len(calls) == 1

    # A completed record is cached, so a duplicate relay finalizer does not
    # issue another HTTP request.
    cached = await resolver.lookup(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-7",
    )
    assert cached == first
    assert len(calls) == 1
    assert calls[0]["url"] == "http://new-api:3000/api/log/token"
    assert "key=" not in calls[0]["url"]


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

    resolver = NewAPIBillingResolver(fetcher=fetcher)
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

    resolver = NewAPIBillingResolver(fetcher=fetcher)
    result = await resolver.lookup(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_id="req-missing",
    )
    assert result is None


def test_batch_selection_preserves_exact_aliases_latest_row_and_copy(monkeypatch):
    from open_webui.utils import new_api_billing

    payload = {"data": [
        {"id": 1, "created_at": 2, "type": 2, "request_id": "req-a", "quota": 1},
        {"id": 2, "created_at": 2, "type": 2, "request_id": "req-a", "quota": 2,
         "other": {"usage": [{"upstream_request_id": "req-b"}]}},
        {"id": 3, "created_at": 2, "type": 5, "request_id": "req-a", "quota": 99},
        {"id": 4, "type": 2, "request_id": "req-ab", "quota": 99,
         "other": {"message": "req-missing", "request_id": True}},
    ]}
    original = new_api_billing._parse_other
    parsed = []

    def parse_once(value):
        parsed.append(value)
        return original(value)

    monkeypatch.setattr(new_api_billing, "_parse_other", parse_once)
    selected = select_new_api_logs(payload, ["req-a", "req-b", "req-missing"])
    assert set(selected) == {"req-a", "req-b"}
    assert selected["req-a"]["quota"] == selected["req-b"]["quota"] == 2
    assert len(parsed) == 3  # One per consume row, independent of target count.
    selected["req-a"]["other"]["usage"][0]["upstream_request_id"] = "changed"
    assert selected["req-b"]["other"]["usage"][0]["upstream_request_id"] == "req-b"
    assert payload["data"][1]["other"]["usage"][0]["upstream_request_id"] == "req-b"


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
async def test_receipt_matching_and_metadata_leave_event_loop_responsive(monkeypatch, batch):
    from open_webui.utils import new_api_billing

    loop = asyncio.get_running_loop()
    main_thread = threading.get_ident()
    started = asyncio.Event()
    release = threading.Event()
    original = new_api_billing._records_from_snapshot

    def slow_receipt_work(payload, targets):
        assert threading.get_ident() != main_thread
        loop.call_soon_threadsafe(started.set)
        assert release.wait(2), "event loop could not release the receipt worker"
        return original(payload, targets)

    monkeypatch.setattr(new_api_billing, "_records_from_snapshot", slow_receipt_work)

    async def fetcher(**_kwargs):
        return {"data": [{"type": 2, "request_id": "req-worker", "quota": 7}]}

    resolver = NewAPIBillingResolver(fetcher=fetcher)
    options = {"base_url": "http://new-api:3000/v1", "api_key": "sk-synthetic"}
    operation = (resolver.lookup_many(**options, request_ids=["req-worker"]) if batch
                 else resolver.lookup(**options, request_id="req-worker"))
    task = asyncio.create_task(operation)
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert not task.done()
    finally:
        release.set()
    result = await task
    record = result["req-worker"] if batch else result
    assert record.cost["new_api_quota"] == 7


@pytest.mark.asyncio
async def test_batch_lookup_matches_all_receipts_from_one_official_snapshot():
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

    resolver = NewAPIBillingResolver(fetcher=fetcher)
    records = await resolver.lookup_many(
        base_url="http://new-api:3000/v1",
        api_key="sk-candidate",
        request_ids=["req-a", "req-b"],
    )

    assert set(records) == {"req-a", "req-b"}
    assert records["req-a"].cost["new_api_quota"] == 10
    assert records["req-b"].cost["new_api_quota"] == 20
    assert len(calls) == 1
    assert calls[0]["url"] == "http://new-api:3000/api/log/token"


@pytest.mark.asyncio
async def test_missing_receipts_are_not_hidden_by_a_shared_snapshot():
    calls = 0

    async def fetcher(**_kwargs):
        nonlocal calls
        calls += 1
        return {"success": True, "data": None}

    resolver = NewAPIBillingResolver(fetcher=fetcher)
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
    assert calls == 2
