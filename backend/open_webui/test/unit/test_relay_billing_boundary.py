import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest

from open_webui.routers import agents as agents_router


def test_native_relay_payloads_preserve_dsh_protocol_fields():
    nested = {
        "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
        "tools": [{"name": "read", "input_schema": {"type": "object"}}],
        "metadata": {"session_id": "stable-session"},
        "thinking": {"type": "enabled", "budget_tokens": 4096},
        "reasoning": {"effort": "high"},
        "prompt_cache_key": "stable-session",
    }
    source = {"model": "display-alias", **nested}

    for mapper in (
        agents_router._openai_relay_payload,
        agents_router._responses_relay_payload,
        agents_router._anthropic_relay_payload,
    ):
        mapped = mapper(source, "provider-model-id")
        assert mapped == {"model": "provider-model-id", **nested}
        assert mapped is not source
        assert mapped["messages"] is source["messages"]

    gemini = agents_router._gemini_relay_payload(source)
    assert gemini == source
    assert gemini is not source
    assert gemini["messages"] is source["messages"]
    assert source["model"] == "display-alias"


def _settlement_args(cost):
    return {
        "user": SimpleNamespace(id="user-relay"),
        "run": SimpleNamespace(id="run-relay"),
        "model_id": "model-relay",
        "usage": {"output_tokens": 3},
        "cost": cost,
        "settlement_key": "agent-relay:run-relay:req-relay",
        "api_path": "/api/v1/wanglab/agents/relay",
    }


def test_relay_credit_requires_joined_new_api_receipt(monkeypatch):
    calls = []

    monkeypatch.setattr(agents_router.Models, "get_model_by_id", lambda *_args: None)

    def add_credit(form_data):
        calls.append(form_data)
        return None, True

    monkeypatch.setattr(agents_router.Credits, "add_credit_by_user_id_once", add_credit)

    # A provider estimate, even when numerically valid, is never a billable
    # relay charge.
    assert not agents_router._settle_relay_credit(
        **_settlement_args({"total_price": 0.5})
    )
    assert not agents_router._settle_relay_credit(
        **_settlement_args({"total_price": 0.5, "new_api_billing_source": "new_api"})
    )
    assert not agents_router._settle_relay_credit(
        **_settlement_args(
            {
                "total_price": 0.5,
                "new_api_request_id": "req-relay",
                "new_api_billing_source": "new_api",
                "new_api_billing_pending": True,
            }
        )
    )
    assert calls == []

    # Only a completed, request-id-bound New API consume record can mutate
    # the balance.
    assert agents_router._settle_relay_credit(
        **_settlement_args(
            {
                "total_price": 0.5,
                "new_api_quota": 250000,
                "new_api_request_id": "req-relay",
                "new_api_billing_source": "new_api",
            }
        )
    )
    assert len(calls) == 1
    assert calls[0].amount == Decimal("-0.5")
    assert calls[0].detail.usage["price_source"] == "new_api"


def test_image_reconciliation_uses_the_native_adapter_settlement_key():
    assert agents_router._relay_credit_key(
        "run-a", "receipt-a", "/api/v1/agents/relay/images"
    ) == "provider:receipt-a"
    assert agents_router._relay_credit_key(
        "run-a", "receipt-a", "/api/v1/agents/relay/chat/completions"
    ) == "agent-relay:run-a:receipt-a"


def test_native_openai_relay_resolves_managed_alias_route():
    model = {
        "id": "Deepseek",
        "urlIdx": 1,
        "api_type": "anthropic",
        "provider_family": "deepseek",
        "catalogModelId": "deepseek-v4-flash",
    }
    provider_model = agents_router._native_openai_provider_model(
        {"Deepseek v4 flash": {"id": "Deepseek v4 flash", "urlIdx": 1}},
        lookup_id="Deepseek",
        model_id="Deepseek",
        model=model,
    )

    assert provider_model is model
    assert (
        agents_router._native_openai_upstream_model(
            {
                "api_type": "anthropic",
                "model_ids": ["Deepseek v4 flash;deepseek-v4-flash"],
            },
            model_id="Deepseek",
            model=model,
        )
        == "deepseek-v4-flash"
    )


@pytest.mark.asyncio
async def test_relay_provider_estimate_is_discarded_without_new_api_id(monkeypatch):
    recorded = []

    monkeypatch.setattr(
        agents_router.Agents,
        "record_usage",
        lambda **kwargs: recorded.append(kwargs),
    )
    monkeypatch.setattr(
        agents_router.Credits,
        "add_credit_by_user_id_once",
        lambda *_args, **_kwargs: pytest.fail("provider estimate must not be billed"),
    )

    await agents_router._record_relay_usage(
        run=SimpleNamespace(
            id="run-estimate", model_id="model-estimate", protocol="openai-completions"
        ),
        user_id="user-estimate",
        raw_usage={"output_tokens": 2, "total_price": 0.75},
        provider_response_id="provider-estimate",
        request_hash="hash-estimate",
        credit_user=SimpleNamespace(id="user-estimate"),
        credit_model_id="model-estimate",
        credit_api_path="/relay",
    )

    assert len(recorded) == 1
    assert recorded[0]["cost"] == {}


@pytest.mark.asyncio
async def test_pending_receipt_wakes_batch_reconciliation_after_persist(monkeypatch):
    recorded = []
    wakes = []
    monkeypatch.setattr(
        agents_router.Agents,
        "record_usage",
        lambda **kwargs: recorded.append(kwargs),
    )
    monkeypatch.setattr(
        agents_router,
        "_wake_pending_relay_reconcile",
        lambda: wakes.append(True),
    )

    await agents_router._record_relay_usage(
        run=SimpleNamespace(
            id="run-pending",
            model_id="model-pending",
            protocol="openai-completions",
        ),
        user_id="user-pending",
        raw_usage={"output_tokens": 3},
        provider_response_id="response-pending",
        request_hash="hash-pending",
        provider_request_id="request-pending",
        billing_base_url="https://new-api.example/v1",
        credit_user=SimpleNamespace(id="user-pending"),
        credit_model_id="model-pending",
        credit_api_path="/relay",
    )

    assert len(recorded) == 1
    assert recorded[0]["provider_usage"]["new_api_billing_pending"] is True
    assert wakes == [True]


@pytest.mark.asyncio
async def test_reconciliation_wake_timer_is_deduplicated_per_event_loop(monkeypatch):
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()
    monkeypatch.setattr(agents_router, "_RELAY_RECONCILE_MIN_AGE_MS", 60_000)
    agents_router._RELAY_RECONCILE_WAKE_EVENTS[loop] = wake
    try:
        agents_router._wake_pending_relay_reconcile()
        timer = agents_router._RELAY_RECONCILE_WAKE_TIMERS[loop]
        agents_router._wake_pending_relay_reconcile()

        assert agents_router._RELAY_RECONCILE_WAKE_TIMERS[loop] is timer
        assert not wake.is_set()
    finally:
        timer = agents_router._RELAY_RECONCILE_WAKE_TIMERS.pop(loop, None)
        if timer is not None:
            timer.cancel()
        agents_router._RELAY_RECONCILE_WAKE_EVENTS.pop(loop, None)
        agents_router._RELAY_RECONCILE_LATEST_DUE.pop(loop, None)


@pytest.mark.asyncio
async def test_reconciliation_wake_bypasses_periodic_recovery_interval(monkeypatch):
    calls = []
    first_pass = asyncio.Event()
    second_pass = asyncio.Event()

    async def reconcile(_app):
        calls.append(asyncio.get_running_loop().time())
        if len(calls) == 1:
            first_pass.set()
        if len(calls) == 2:
            second_pass.set()
        return 0

    monkeypatch.setattr(
        agents_router, "reconcile_pending_relay_billing_once", reconcile
    )
    monkeypatch.setattr(agents_router, "_RELAY_RECONCILE_INTERVAL_SECONDS", 60)
    monkeypatch.setattr(agents_router, "_RELAY_RECONCILE_MIN_AGE_MS", 0)

    task = asyncio.create_task(
        agents_router.periodic_pending_relay_billing_reconcile(SimpleNamespace())
    )
    try:
        await asyncio.wait_for(first_pass.wait(), timeout=1)
        for _ in range(5):
            agents_router._wake_pending_relay_reconcile()
        await asyncio.wait_for(second_pass.wait(), timeout=1)
        assert len(calls) == 2
        assert calls[1] - calls[0] < 1
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
