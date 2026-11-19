import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from open_webui.models.agents import AgentRunNotFound
from open_webui.routers import agents as agents_router


@pytest.mark.asyncio
@pytest.mark.parametrize("request_id", [None, "late-request"])
async def test_removed_run_receipt_does_not_wake_reconciliation_or_charge(monkeypatch, request_id):
    calls = []

    def removed(**receipt):
        calls.append(receipt)
        raise AgentRunNotFound("Agent run not found")

    monkeypatch.setattr(agents_router.Agents, "record_usage", removed)
    monkeypatch.setattr(agents_router, "_wake_pending_relay_reconcile",
                        lambda: pytest.fail("removed receipt must not wake reconciliation"))
    monkeypatch.setattr(agents_router, "_settle_relay_credit",
                        lambda **_kwargs: pytest.fail("removed receipt must not charge"))
    with pytest.raises(AgentRunNotFound, match="Agent run not found"):
        await agents_router._record_relay_usage(
            run=SimpleNamespace(id="removed-run", model_id="model", protocol="openai-completions"),
            user_id="owner", raw_usage={"output_tokens": 7},
            provider_response_id="response", request_hash="hash",
            provider_request_id=request_id, billing_base_url="https://gateway.test/v1",
            credit_user=SimpleNamespace(id="owner"), credit_model_id="model", credit_api_path="/relay",
        )
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_early_request_receipt_for_removed_run_fails_before_forwarding(monkeypatch):
    request = SimpleNamespace(state=SimpleNamespace())
    upstream = SimpleNamespace(
        status=200, headers={agents_router.NEW_API_REQUEST_ID_HEADER: "early-request"},
    )

    def removed(**_receipt):
        raise AgentRunNotFound("Agent run not found")

    monkeypatch.setattr(agents_router.Agents, "record_usage", removed)
    monkeypatch.setattr(agents_router, "_wake_pending_relay_reconcile",
                        lambda: pytest.fail("removed receipt must not wake reconciliation"))
    with pytest.raises(AgentRunNotFound, match="Agent run not found"):
        await agents_router._remember_relay_request(
            request, upstream,
            run=SimpleNamespace(id="removed-run", model_id="model", protocol="openai-completions"),
            user=SimpleNamespace(id="owner"), base_url="https://gateway.test/v1",
            model_id="model", api_path="/relay", request_purpose=None,
        )
    assert request.state.new_api_request_id == "early-request"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    ValueError("Agent run not found"),
    OperationalError("statement", {}, RuntimeError("database unavailable")),
])
async def test_receipt_owner_and_database_failures_still_propagate(monkeypatch, failure):
    def fail(**_receipt):
        raise failure

    monkeypatch.setattr(agents_router.Agents, "record_usage", fail)
    with pytest.raises(type(failure)) as raised:
        await agents_router._record_relay_usage(
            run=SimpleNamespace(id="existing-run", model_id="model", protocol="openai-completions"),
            user_id="owner", raw_usage={"output_tokens": 7},
            provider_response_id="response", request_hash="hash",
        )
    assert raised.value is failure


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


def test_relay_credit_charges_the_runs_payer(monkeypatch):
    calls = []
    monkeypatch.setattr(agents_router.Models, "get_model_by_id", lambda *_args: None)
    monkeypatch.setattr(agents_router.Credits, "add_credit_by_user_id_once", lambda form_data: (calls.append(form_data), (None, True))[1])
    cost = {"total_price": 0.5, "new_api_quota": 250000, "new_api_request_id": "req-relay", "new_api_billing_source": "new_api"}
    # A conversation about a research group's shared paper: the run names the group's PI as payer.
    args = {**_settlement_args(dict(cost)), "run": SimpleNamespace(id="run-relay", config={"credit_payer_id": "pi"})}
    assert agents_router._settle_relay_credit(**args)
    assert calls[0].user_id == "pi" and calls[0].detail.api_params["used_by"] == "user-relay"
    assert agents_router._settle_relay_credit(**_settlement_args(dict(cost)))
    assert calls[1].user_id == "user-relay" and "used_by" not in calls[1].detail.api_params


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


@pytest.mark.parametrize("entry,expected", [
    ({"created_at": 1_762_900_000}, 1_762_900_000),
    ({}, None),
])
def test_usage_log_time_follows_the_new_api_consume_log(entry, expected):
    assert agents_router._new_api_log_time(entry) == expected


def test_pending_receipts_retry_on_a_short_schedule(monkeypatch):
    async def scenario():
        calls = []

        async def reconcile(_app):
            # New API has not committed the consume row yet.
            calls.append(asyncio.get_running_loop().time())
            return 0

        monkeypatch.setattr(agents_router, "reconcile_pending_relay_billing_once", reconcile)
        monkeypatch.setattr(agents_router, "_RELAY_RECONCILE_INTERVAL_SECONDS", 60)
        monkeypatch.setattr(agents_router, "_RELAY_RECONCILE_RETRY_SECONDS", (0.01, 0.02))
        monkeypatch.setattr(agents_router, "_RELAY_RECONCILE_MIN_AGE_MS", 0)
        task = asyncio.create_task(
            agents_router.periodic_pending_relay_billing_reconcile(SimpleNamespace())
        )
        try:
            await asyncio.sleep(0.01)
            agents_router._wake_pending_relay_reconcile()  # A stream ends with a receipt.
            for _ in range(100):
                if len(calls) >= 4:
                    break
                await asyncio.sleep(0.01)
            # Wake pass, then two short retries; the next waits the full interval.
            assert len(calls) == 4
            assert calls[3] - calls[1] < 1
            await asyncio.sleep(0.1)
            assert len(calls) == 4
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())
