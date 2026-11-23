import time
import copy
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.models import agents as agent_models, credits as credit_models
from open_webui.models.agents import AgentRun, AgentUsage, Agents
from open_webui.models.credits import (
    LIBRARY_GUIDE_TRANSFER_PREFIX,
    Credit,
    CreditLog,
    CreditLogSimpleModel,
    billing_records,
)
from open_webui.models.users import User
from open_webui.routers import agents as relay
from open_webui.utils.new_api_billing import NewAPIBillingRecord, merge_new_api_billing_record

@pytest.fixture(autouse=True)
def billing_catalog(monkeypatch):
    from open_webui.utils import new_api_billing
    monkeypatch.setattr(new_api_billing, 'billing_model_metadata', lambda _id, **_kwargs: None)
    from open_webui.utils.billing_settings import BillingSettings, INITIAL_GROUP_MULTIPLIERS
    from open_webui.utils.model_presentation import normalize_model_group
    groups = {normalize_model_group(name).casefold(): rate for name, rate in INITIAL_GROUP_MULTIPLIERS.items()}
    monkeypatch.setattr(new_api_billing, 'load_billing_settings', lambda: (BillingSettings(default_multiplier='1.05', groups=groups), 1))



@pytest.fixture
def billing_runtime(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    for model in (AgentRun, AgentUsage, Credit, CreditLog, User):
        model.__table__.create(engine)
    user = SimpleNamespace(id="owner", name="Owner")
    now = int(time.time() * 1000)
    runs = {}
    with Session(engine) as db:
        db.add(User(id=user.id, name=user.name, email="owner@example.test", role="user",
                    created_at=1, updated_at=1, last_active_at=1))
        db.add(Credit(id="balance", user_id=user.id, credit=Decimal("10"), created_at=1, updated_at=1))
        for index, status in enumerate(("completed", "cancelled", "failed")):
            run = AgentRun(
                id=f"run-{index}", session_id=f"session-{index}", user_id=user.id,
                chat_id="original" if index < 2 else "branch", harness_session_id=f"dsh-{index}",
                message_id=f"message-{index}", model_id="model", protocol="openai-responses",
                status=status, task_id=f"task-{index}", request_payload="encrypted-unused", config={},
                created_at=now - 1000, updated_at=now, finished_at=now,
            )
            db.add(run)
            runs[status] = SimpleNamespace(id=run.id, model_id=run.model_id, protocol=run.protocol)
        db.commit()

    @contextmanager
    def database():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    receipts = {}

    async def resolve(usage, *, request_id, **_kwargs):
        record = receipts.get(request_id)
        return (merge_new_api_billing_record(usage, record), record) if record else (usage, None)

    monkeypatch.setattr(agent_models, "get_db_context", database)
    monkeypatch.setattr(credit_models, "get_db", database)
    monkeypatch.setattr(relay.Users, "get_user_by_id", lambda _id: user)
    monkeypatch.setattr(relay.Models, "get_model_by_id", lambda _id, **_kwargs: None)
    monkeypatch.setattr(relay, "resolve_new_api_usage", resolve)
    monkeypatch.setattr(relay, "_wake_pending_relay_reconcile", lambda: None)
    monkeypatch.setattr(relay, "_RELAY_RECONCILE_MIN_AGE_MS", 0)
    monkeypatch.setattr(relay, "_RELAY_RECONCILE_CURSORS", {})
    app = SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        OPENAI_API_BASE_URLS=["https://new-api.test/v1"], OPENAI_API_KEYS=["test-key"],
    )))
    yield engine, user, runs, receipts, app
    engine.dispose()


async def remember(user, run, request_id):
    await relay._remember_relay_request(
        SimpleNamespace(state=SimpleNamespace()),
        SimpleNamespace(status=200, headers={"X-Oneapi-Request-Id": request_id}),
        run=run, user=user, base_url="https://new-api.test/v1", model_id="model",
        api_path="/api/v1/agents/relay/responses", request_purpose=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 429, 502])
async def test_rejected_request_does_not_create_a_pending_charge(billing_runtime, status):
    engine, user, runs, receipts, app = billing_runtime
    request = SimpleNamespace(state=SimpleNamespace())
    request_id = await relay._remember_relay_request(
        request, SimpleNamespace(status=status, headers={"X-Oneapi-Request-Id": "rejected"}),
        run=runs["failed"], user=user, base_url="https://new-api.test/v1", model_id="model",
        api_path="/api/v1/agents/relay/responses", request_purpose=None,
    )
    assert request_id == request.state.new_api_request_id == "rejected"
    assert await relay.reconcile_pending_relay_billing_once(app) == 0
    with Session(engine) as db:
        assert db.query(AgentUsage).count() == 0
        assert db.query(CreditLog).count() == 0
        assert db.query(Credit).one().credit == Decimal("10")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["completed", "cancelled", "failed"])
async def test_issued_request_survives_stop_missing_body_and_repeated_finalization(billing_runtime, status):
    engine, user, runs, receipts, app = billing_runtime
    run = runs[status]
    await remember(user, run, "request")
    assert await relay.reconcile_pending_relay_billing_once(app) == 0
    receipts["request"] = NewAPIBillingRecord.from_log("request", {
        "request_id": "request", "quota": 500, "prompt_tokens": 17, "completion_tokens": 0,
    })
    # A restarted reconciler needs only the stored request, including when no
    # assistant response body or final usage event reached the browser.
    assert await relay.reconcile_pending_relay_billing_once(app) == 1
    await relay._record_relay_usage(
        run=run, user_id=user.id, raw_usage={"input_tokens": 9000, "total_tokens": 9000},
        provider_response_id="response", provider_request_id="request", request_hash="same-prompt",
        billing_base_url="https://new-api.test/v1", credit_model_id="model",
    )
    assert await relay.reconcile_pending_relay_billing_once(app) == 0
    with Session(engine) as db:
        assert db.query(AgentUsage).count() == 1
        receipt = db.query(AgentUsage).one()
        assert receipt.uncached_input_tokens == 17
        assert receipt.total_tokens is None
        assert not receipt.provider_usage.get("new_api_billing_pending")
        db.add(AgentUsage(
            id="native-mirror", run_id=run.id, user_id=user.id, provider="dsh",
            step_key="1:1", idempotency_key="native-step", uncached_input_tokens=9000,
            output_tokens=9000, total_tokens=18000, created_at=int(time.time() * 1000),
        ))
        db.commit()
        assert Agents.usage_totals(run.id, db=db)["input_tokens"] == 17
        assert db.query(CreditLog).count() == 1
        assert db.query(Credit).one().credit == Decimal("9.99895")
        charges = billing_records(user_ids=[user.id])
        assert db.scalar(select(func.sum(charges.c.total_cost))) == Decimal("0.00105")
        assert Agents.usage_totals(run.id, db=db)["total_price"] == 0.00105


@pytest.mark.asyncio
async def test_edit_and_branch_pay_only_for_new_requests_even_with_identical_prompts(billing_runtime):
    engine, user, runs, receipts, app = billing_runtime
    for index, run in enumerate(runs.values()):
        request_id = f"request-{index}"
        await remember(user, run, request_id)
        await relay._record_relay_usage(
            run=run, user_id=user.id, raw_usage={"input_tokens": 999, "output_tokens": 999},
            provider_response_id=f"response-{index}", provider_request_id=request_id,
            request_hash="identical-prompt", billing_base_url="https://new-api.test/v1",
        )
        receipts[request_id] = NewAPIBillingRecord.from_log(request_id, {
            "request_id": request_id, "quota": 1000, "prompt_tokens": 10, "completion_tokens": 2,
        })
    assert await relay.reconcile_pending_relay_billing_once(app) == 3
    assert await relay.reconcile_pending_relay_billing_once(app) == 0
    with Session(engine) as db:
        assert db.query(AgentUsage).count() == 3
        assert db.query(CreditLog).count() == 3
        charges = billing_records(user_ids=[user.id])
        assert db.scalar(select(func.sum(charges.c.total_tokens))) == 36
        assert db.scalar(select(func.sum(charges.c.total_cost))) == Decimal("0.0063")
        assert db.query(Credit).one().credit == Decimal("9.9937")
        assert {
            Decimal(str(log.summary["usage"]["total_price"]))
            for log in db.query(CreditLog).all()
        } == {Decimal("0.0021")}


def test_billing_log_displays_the_original_settled_amount():
    log = CreditLogSimpleModel.model_validate(
        {
            "user_id": "owner",
            "detail": {
                "usage": {
                    "new_api_billing_source": "new_api",
                    "new_api_quota": 1000,
                    "new_api_billing_multiplier": "1.05",
                    "total_cost": 0.0021,
                    "total_price": 0.0021,
                }
            },
        }
    )

    usage = log.detail.usage.model_dump()
    assert usage["total_cost"] == Decimal("0.0021")
    assert usage["total_price"] == Decimal("0.0021")


def test_shared_guide_transfer_counts_the_original_call_once_under_the_payer(billing_runtime):
    from open_webui.models.groups import Group, GroupMember
    from open_webui.models.models import Model
    from open_webui.utils.subscription_usage import query_usage_rows

    engine, owner, *_ = billing_runtime
    for model in (Group, GroupMember, Model):
        model.__table__.create(engine)
    model = {"id": "guide-model", "name": "Guide model"}
    source = "guide-receipt"
    key = f"{LIBRARY_GUIDE_TRANSFER_PREFIX}{source}"
    cost = Decimal("0.105")
    with Session(engine) as db:
        db.add_all([
            User(id="pi", name="PI", email="pi@example.test", role="user",
                 created_at=1, updated_at=1, last_active_at=1),
            GroupMember(id="member", group_id="lab", user_id="pi", created_at=1, updated_at=1),
            CreditLog(id=source, user_id=owner.id, credit=Decimal("9.895"),
                      idempotency_key="provider:guide", created_at=10,
                      detail={"api_params": {"model": model}, "usage": {
                          "new_api_billing_source": "new_api", "new_api_quota": 50000,
                          "new_api_billing_multiplier": "1.05", "input_tokens": 12, "output_tokens": 3,
                      }}),
            # Same-period personal usage without a transfer remains attributed to the owner.
            CreditLog(id="personal-receipt", user_id=owner.id, credit=Decimal("9.875"), created_at=11,
                      detail={"api_params": {"model": model}, "usage": {
                          "total_price": "0.02", "input_tokens": 4, "output_tokens": 2,
                      }}),
        ])
        db.commit()

        for user_id, price, balance in ((owner.id, -cost, "9.98"), ("pi", cost, "9.895")):
            db.add(CreditLog(id=f"transfer-{user_id}", user_id=user_id, credit=Decimal(balance),
                             idempotency_key=key, created_at=20,
                             detail={"api_params": {"model": model,
                                                    "source_credit_log_id": source},
                                     "usage": {"total_price": str(price)}}))
        db.commit()

        assert db.query(CreditLog).count() == 4
        for user_id, expected_price in ((owner.id, -cost), ("pi", cost)):
            log = credit_models.CreditLogs.get_credit_log_by_page(user_ids=[user_id])[0]
            assert log.detail.usage.total_price == expected_price
        records = billing_records()
        assert db.execute(select(records.c.id, records.c.user_id, records.c.created_at,
                                 records.c.total_tokens, records.c.total_cost)
                          .order_by(records.c.created_at)).all() == [
            (source, "pi", 10, 15, cost),
            ("personal-receipt", owner.id, 11, 6, Decimal("0.02")),
        ]
        group_records = billing_records(group_id="lab")
        assert db.scalars(select(group_records.c.id)).all() == [source]
        for user_id, expected in ((owner.id, (Decimal("0.02"), 6)), ("pi", (cost, 15))):
            rows, _, _ = query_usage_rows(user_id, 1, 15, db=db)
            assert [(row["requests"], row["cost"], row["tokens"]) for row in rows] == [(1, *expected)]
        assert query_usage_rows("pi", 15, 25, db=db)[0] == []


@pytest.mark.parametrize("tool,old_name", [("search", "Search"), ("fetch", "Fetch")])
def test_historical_tool_names_are_projected_without_rewriting_receipts(
    billing_runtime, tool, old_name,
):
    engine, user, _runs, _receipts, _app = billing_runtime
    model_id = f"deepseek-{tool}"
    legacy_summary = {
        "api_params": {"model": {"id": model_id, "name": old_name}},
        "usage": {
            "total_price": 0.0125,
            "total_cost": 0.0125,
            "new_api_billing_source": "new_api",
            "new_api_quota": 6250,
            "new_api_billing_multiplier": "1",
            "web_tool_billing": {"tool": tool, "pricing_source": "new_api"},
        },
    }
    original = copy.deepcopy(legacy_summary)
    with Session(engine) as db:
        db.add(CreditLog(
            id="historical-tool", user_id=user.id, credit=Decimal("9.9875"),
            detail=legacy_summary, idempotency_key="provider:historical", created_at=1,
        ))
        db.commit()
        # Simulate the persisted projection written by the previous release.
        db.execute(CreditLog.__table__.update().values(summary=legacy_summary))
        db.commit()

    logs = credit_models.CreditLogs.get_credit_log_by_page(
        user_ids=[user.id], text_query=f"web_{tool}",
    )
    assert len(logs) == 1
    assert logs[0].detail.api_params.model.id == model_id
    assert logs[0].detail.api_params.model.name == f"web_{tool}"
    assert logs[0].detail.usage.total_price == Decimal("0.0125")
    assert credit_models.CreditLogs.count_credit_log(text_query=old_name) == 1
    with Session(engine) as db:
        charges = billing_records(user_ids=[user.id])
        row = db.execute(select(charges.c.model_name, charges.c.total_cost)).one()
        assert row.model_name == f"web_{tool}"
        assert row.total_cost == Decimal("0.0125")
        stored = db.query(CreditLog).one()
        assert stored.detail == stored.summary == original
        assert stored.idempotency_key == "provider:historical"
        assert stored.credit == Decimal("9.9875")
        assert db.query(CreditLog).count() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["gpt-image-2.5", "nano-banana-2", "grok-image"])
async def test_delayed_image_receipts_keep_upstream_cost(billing_runtime, model):
    engine, user, runs, receipts, app = billing_runtime
    run = runs["cancelled"]
    await remember(user, run, "image-request")
    receipts["image-request"] = NewAPIBillingRecord.from_log("image-request", {
        "request_id": "image-request", "model_name": model, "quota": 250000,
        "prompt_tokens": 10, "completion_tokens": 0,
    })
    assert await relay.reconcile_pending_relay_billing_once(app) == 1
    assert await relay.reconcile_pending_relay_billing_once(app) == 0
    with Session(engine) as db:
        assert db.query(Credit).one().credit == Decimal("9.5")
        assert db.query(CreditLog).count() == 1
        assert Decimal(db.query(AgentUsage).one().cost["new_api_billing_multiplier"]) == 1
        assert Agents.usage_totals(run.id, db=db)["total_price"] == 0.5
        charges = billing_records(user_ids=[user.id])
        assert db.scalar(select(func.sum(charges.c.total_cost))) == Decimal("0.5")


@pytest.mark.asyncio
@pytest.mark.parametrize("model,old_multiplier", [
    ("gpt-6-sol", None),
    ("claude-sonnet-5-5", "1.05"),
    ("gemini-4-argon", "1.05"),
])
async def test_retry_after_policy_change_keeps_the_previously_charged_amount(billing_runtime, model, old_multiplier):
    engine, user, runs, receipts, app = billing_runtime
    run = runs["completed"]
    legacy_cost = {
        "new_api_request_id": "before-update", "new_api_billing_source": "new_api",
        "new_api_quota": 500, "total_price": 0.001,
    }
    old_amount = Decimal("0.001") * Decimal(old_multiplier or "1")
    legacy_cost["total_price"] = float(old_amount)
    if old_multiplier is not None:
        legacy_cost["new_api_billing_multiplier"] = old_multiplier
    assert relay._settle_relay_credit(
        user=user, run=run, model_id="model", usage={}, cost=legacy_cost,
        settlement_key="provider:before-update", api_path="/api/v1/agents/relay/responses",
    ) is True
    # A process can stop after the credit commit, before its usage row is settled.
    await remember(user, run, "before-update")
    receipts["before-update"] = NewAPIBillingRecord.from_log("before-update", {
        "request_id": "before-update", "model_name": model, "quota": 500,
        "prompt_tokens": 10, "completion_tokens": 2,
    })
    assert await relay.reconcile_pending_relay_billing_once(app) == 1
    with Session(engine) as db:
        assert db.query(CreditLog).count() == 1
        assert db.query(Credit).one().credit == Decimal("10") - old_amount
        assert Agents.usage_totals(run.id, db=db)["total_price"] == float(old_amount)
        assert db.query(AgentUsage).one().cost.get("new_api_billing_multiplier") == old_multiplier


@pytest.mark.asyncio
async def test_unavailable_old_receipt_cannot_block_new_settlements(billing_runtime):
    engine, user, runs, receipts, app = billing_runtime
    run = runs["completed"]
    await remember(user, run, "old-missing")
    await remember(user, run, "new-paid")
    with Session(engine) as db:
        old = db.query(AgentUsage).filter(AgentUsage.provider_usage["new_api_request_id"].as_string() == "old-missing").one()
        old.created_at -= 10000
        db.commit()
    receipts["new-paid"] = NewAPIBillingRecord.from_log("new-paid", {
        "request_id": "new-paid", "quota": 1000, "prompt_tokens": 10, "completion_tokens": 2,
    })
    assert await relay.reconcile_pending_relay_billing_once(app, limit=1) == 0
    assert await relay.reconcile_pending_relay_billing_once(app, limit=1) == 1
    with Session(engine) as db:
        assert db.query(CreditLog).count() == 1
        assert db.query(Credit).one().credit == Decimal("9.9979")
