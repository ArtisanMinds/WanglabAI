"""Per-cycle usage: bounds, SQL aggregation, projection and deterministic suggestions."""

from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from open_webui.models import credits, subscriptions, users
from open_webui.models.models import Model
from open_webui.routers import subscriptions as routes
from open_webui.utils import subscription_usage as usage

DAY = 86400
ANCHOR = 1_789_545_600 - 10 * 3600  # 2026-09-16 06:00 Asia/Shanghai
NOW = ANCHOR + 5 * DAY + 3600  # 2026-09-21 07:00 Asia/Shanghai


def _sub(**overrides):
    values = dict(
        user_id="alice", plan="subscription", starts_at=ANCHOR - 40 * DAY, ends_at=NOW + 60 * DAY,
        timezone="Asia/Shanghai", balance_reset_interval_days=30, balance_reset_anchor_at=ANCHOR,
        balance_reset_credit=Decimal("10"), balance_reset_last_at=ANCHOR,
    )
    values.update(overrides)
    return subscriptions.UserSubscriptionModel(**values)


def _charge(log_id, user_id, model_id, cost, at, name=None, usage=None):
    model = {"id": model_id} if model_id else {}
    if name:
        model["name"] = name
    return credits.CreditLog(
        id=log_id, user_id=user_id, credit=Decimal("0"), created_at=at,
        detail={"api_params": {"model": model} if model_id else {}, "desc": "charge",
                "usage": {"total_price": cost, **(usage or {"input_tokens": 10, "output_tokens": 5})}},
    )


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'usage.db'}", connect_args={"check_same_thread": False})
    for model in (users.User, credits.Credit, credits.CreditLog, subscriptions.UserSubscription,
                  subscriptions.SubscriptionEvent, Model):
        model.__table__.create(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def get_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    for module in (usage, subscriptions, credits, routes):
        monkeypatch.setattr(module, "get_db", get_db)
    monkeypatch.setattr(users, "get_db_context", lambda db=None, *a, **k: get_db() if db is None else _same(db))

    with get_db() as db:
        for user_id in ("alice", "bob"):
            db.add(users.User(id=user_id, name=user_id, email=f"{user_id}@example.test", role="user",
                              created_at=ANCHOR, updated_at=ANCHOR, last_active_at=ANCHOR))
        rows = []
        for index in range(6):  # current period, days 0..2
            rows.append(_charge(f"big-{index}", "alice", "gpt-big", 1.0, ANCHOR + (index % 3) * DAY + 60, "GPT Big"))
        for index in range(4):
            rows.append(_charge(f"mini-{index}", "alice", "mini", 0.05, ANCHOR + 2 * DAY + index, "Mini"))
        for index in range(3):  # previous period
            rows.append(_charge(f"prev-{index}", "alice", "gpt-big", 1.0, ANCHOR - 10 * DAY + index))
        rows.append(_charge("reset", "alice", None, 0, ANCHOR + 10))  # balance reset: no model
        rows.append(_charge("bob", "bob", "gpt-big", 5.0, ANCHOR + 100))
        rows.append(_charge("old", "alice", "gpt-big", 9.0, ANCHOR - 31 * DAY))
        rows.append(_charge("future", "alice", "gpt-big", 9.0, ANCHOR + 30 * DAY))
        db.add_all(rows)
        db.commit()
    yield get_db
    engine.dispose()


@contextmanager
def _same(db):
    yield db


# --------------------------------------------------------------------------
# Windows
# --------------------------------------------------------------------------


def test_window_is_the_running_balance_period():
    windows = usage.compute_usage_windows(_sub(), NOW)
    assert windows["basis"] == "subscription"
    assert windows["current"] == (ANCHOR, ANCHOR + 30 * DAY)
    assert windows["previous"] == (ANCHOR - 30 * DAY, ANCHOR)
    assert windows["next_reset_at"] == ANCHOR + 30 * DAY


def test_window_before_the_first_scheduled_reset_starts_at_activation():
    started = NOW - 3600
    windows = usage.compute_usage_windows(
        _sub(starts_at=started, balance_reset_anchor_at=NOW + 2 * DAY, balance_reset_last_at=NOW + 2 * DAY), NOW
    )
    assert windows["current"] == (started, NOW + 32 * DAY)
    assert windows["previous"] == (started - 30 * DAY, started)


@pytest.mark.parametrize("subscription", [None, _sub(ends_at=NOW - 1)])
def test_window_falls_back_to_the_calendar_month(subscription):
    windows = usage.compute_usage_windows(subscription, NOW)
    assert windows["basis"] == "calendar_month"
    # 2026-09-01 / 2026-10-01 / 2026-08-01 00:00 Asia/Shanghai
    assert windows["current"] == (1_788_192_000, 1_790_784_000)
    assert windows["previous"] == (1_785_513_600, 1_788_192_000)


# --------------------------------------------------------------------------
# Aggregation
# --------------------------------------------------------------------------


def test_admin_and_personal_usage_share_the_same_settled_totals(ledger):
    report = usage.build_billing_report(ANCHOR, ANCHOR + 30 * DAY, ["alice"])
    personal = usage.build_usage_report(
        user_id="alice", subscription=_sub(), balance=Decimal("3.8"), reset_cards=0, now=NOW,
    )["current"]
    assert report["usage"] == {key: value for key, value in personal.items() if key != "projection"}
    assert report["user_rows"][0]["requests"] == personal["requests"]
    assert report["user_rows"][0]["total_tokens"] == personal["tokens"]
    all_users = usage.build_billing_report(ANCHOR, ANCHOR + 30 * DAY)
    assert all_users["usage"]["requests"] == personal["requests"] + 1
    assert all_users["total_credit"] == pytest.approx(11.2)


def test_exact_account_drilldown_does_not_include_other_users_matching_model(ledger):
    logs = credits.CreditLogs.get_log_by_time_paged(
        ANCHOR, ANCHOR + 30 * DAY, text_query="gpt-big", exact_user_id="bob",
    )
    assert [log.id for log in logs] == ["bob"]
    assert credits.CreditLogs.count_credit_log_by_time(
        ANCHOR, ANCHOR + 30 * DAY, text_query="gpt-big", exact_user_id="bob",
    ) == 1
    assert credits.CreditLogs.count_credit_log(exact_user_id="missing") == 0


def test_admin_cache_rate_is_weighted_by_input_and_keeps_unknown_cache_unavailable(ledger):
    with ledger() as db:
        db.add_all([
            _charge("cached-a", "alice", "cached", 0.1, NOW, usage={
                "uncached_input_tokens": 10, "cache_read_tokens": 90, "output_tokens": 5,
            }),
            _charge("cached-b", "bob", "cached", 0.2, NOW, usage={
                "uncached_input_tokens": 100, "cache_read_tokens": 0, "output_tokens": 5,
            }),
        ])
        db.commit()
    report = usage.build_billing_report(NOW, NOW + 1)
    assert report["usage"]["cache_hit_rate"] == pytest.approx(0.45)
    by_user = {row["user_id"]: row for row in report["user_rows"]}
    assert by_user["alice"]["cache_hit_rate"] == pytest.approx(0.9)
    assert by_user["bob"]["cache_hit_rate"] == 0
    assert usage.build_billing_report(ANCHOR, NOW + 1)["usage"]["cache_hit_rate"] is None


def test_report_aggregates_only_this_users_settled_charges(ledger):
    report = usage.build_usage_report(
        user_id="alice", subscription=_sub(), balance=Decimal("3.8"), reset_cards=1, now=NOW, lang="en",
    )
    current, previous = report["current"], report["previous"]
    assert report["basis"] == "subscription" and report["quota"] == 10.0 and report["reset_cards"] == 1
    assert current["total_cost"] == pytest.approx(6.2) and current["requests"] == 10
    assert current["tokens"] == 150
    assert current["token_requests"] == 10
    assert current["token_request_tokens"] == 150
    assert current["active_days"] == 3
    assert [(m["id"], m["name"], m["requests"]) for m in current["by_model"]] == [
        ("gpt-big", "GPT Big", 6), ("mini", "Mini", 4),
    ]
    assert current["by_model"][0]["share"] == pytest.approx(0.9677, abs=1e-4)
    assert current["by_model"][1]["avg_cost"] == pytest.approx(0.05)
    # Day series covers the whole period (future days are 0) with local dates.
    assert len(current["by_day"]) == 31
    assert [d["date"] for d in current["by_day"][:6]] == [
        "2026-09-16", "2026-09-17", "2026-09-18", "2026-09-19", "2026-09-20", "2026-09-21",
    ]
    assert current["by_day"][-1]["date"] == "2026-10-16"
    assert [d["requests"] for d in current["by_day"]] == [2, 2, 6] + [0] * 28
    # Each day carries its own model split for the clickable trend.
    assert sum(m["requests"] for m in current["by_day"][2]["by_model"]) == 6
    assert all(day["by_model"] == [] for day in current["by_day"][3:])
    costs = [m["cost"] for m in current["by_day"][2]["by_model"]]
    assert costs == sorted(costs, reverse=True)
    assert previous["total_cost"] == pytest.approx(3.0) and previous["requests"] == 3
    assert len(previous["by_day"]) == 31 and previous["by_day"][20]["requests"] == 3
    assert "_cost" not in current and "_models" not in previous


def test_exact_token_buckets_and_cache_rate_come_from_settled_receipt(ledger):
    with ledger() as db:
        db.add(_charge(
            "bucketed", "alice", "gpt-big", 0.25, ANCHOR + 4 * DAY + 80,
            usage={
                "total_price": 0.25,
                "input_tokens": 55,
                "uncached_input_tokens": 30,
                "cache_read_tokens": 20,
                "cache_write_tokens": 5,
                "output_tokens": 15,
                "total_tokens": 70,
            },
        ))
        db.commit()

    current = usage.build_usage_report(
        user_id="alice", subscription=_sub(), balance=Decimal("3.8"), reset_cards=0, now=NOW,
    )["current"]
    day = current["by_day"][4]
    assert day["tokens"] == 70
    assert day["input_tokens"] == 55
    assert day["uncached_input_tokens"] == 30
    assert day["cache_read_tokens"] == 20
    assert day["cache_write_tokens"] == 5
    assert day["output_tokens"] == 15
    assert day["cache_hit_rate"] == pytest.approx(20 / 55)
    assert day["token_breakdown_available"] is True
    model = next(item for item in day["by_model"] if item["id"] == "gpt-big")
    assert model["input_tokens"] == 55
    assert model["uncached_input_tokens"] == 30
    assert model["cache_read_tokens"] == 20
    assert model["cache_write_tokens"] == 5
    assert model["output_tokens"] == 15
    assert model["cache_hit_rate"] == pytest.approx(20 / 55)
    assert next(item for item in current["by_model"] if item["id"] == "gpt-big")["cache_hit_rate"] is None
    # Existing legacy receipts lack cache-read buckets, so the combined rate
    # remains unavailable instead of presenting missing data as a zero rate.
    assert current["cache_hit_rate"] is None
    assert current["token_breakdown_available"] is False


def test_other_model_bucket_preserves_token_buckets_and_unknown_cache_rate():
    rows = []
    for index in range(13):
        rows.append({
            "day": 0,
            "model_id": f"model-{index:02d}",
            "model_name": f"Model {index}",
            "requests": 1,
            "cost": Decimal("1"),
            "tokens": 100,
            "input_tokens": 80,
            "uncached_input_tokens": 50,
            "cache_read_tokens": 30,
            "cache_write_tokens": 2,
            "cache_read_unreported": 1 if index == 12 else 0,
            "output_tokens": 20,
            "images": 0,
            "unknown_images": 0,
        })

    report = usage.summarize_window(
        rows,
        (ANCHOR, ANCHOR + DAY),
        origin=ANCHOR,
        tz_name="Asia/Shanghai",
    )
    other = report["by_model"][-1]
    day_other = report["by_day"][0]["by_model"][-1]
    for item in (other, day_other):
        assert item["other"] is True
        assert item["requests"] == 2
        assert item["tokens"] == 200
        assert item["input_tokens"] == 160
        assert item["uncached_input_tokens"] == 100
        assert item["cache_read_tokens"] == 60
        assert item["cache_write_tokens"] == 4
        assert item["output_tokens"] == 40
        assert item["cache_hit_rate"] is None


def test_usage_of_a_removed_model_keeps_its_logged_name_or_id(ledger):
    # No ``model`` row exists for these ids: they were deleted after the charges.
    with ledger() as db:
        db.add_all([
            _charge("gone-named", "alice", "retired-named", 0.5, ANCHOR + 120, "Retired Model"),
            _charge("gone-bare", "alice", "retired-bare", 0.4, ANCHOR + 121),
        ])
        db.commit()
        assert db.query(Model).count() == 0
    report = usage.build_usage_report(
        user_id="alice", subscription=_sub(), balance=Decimal("3"), reset_cards=0, now=NOW, lang="en",
    )
    names = {item["id"]: item["name"] for item in report["current"]["by_model"]}
    assert names["retired-named"] == "Retired Model"
    assert names["retired-bare"] == "retired-bare"


def test_projection_reports_early_run_out(ledger):
    report = usage.build_usage_report(
        user_id="alice", subscription=_sub(), balance=Decimal("3.8"), reset_cards=0, now=NOW, lang="en",
    )
    projection = report["current"]["projection"]
    elapsed = 5 * DAY + 3600
    rate = Decimal("6.2") / elapsed
    runout = NOW + int(Decimal("3.8") / rate)
    assert projection["elapsed_seconds"] == elapsed
    assert projection["runout_at"] == runout
    assert projection["runs_out_early"] is True
    assert projection["days_early"] == -(-(ANCHOR + 30 * DAY - runout) // DAY)
    assert projection["daily_average"] == pytest.approx(float(rate * DAY), rel=1e-6)


def test_pace_right_after_a_reset_is_not_extrapolated():
    summary = {"start": NOW - 60, "end": NOW - 60 + 30 * DAY, "_cost": Decimal("1")}
    projection = usage.project_window(summary, now=NOW, balance=Decimal("9"), basis="subscription")
    # One request one minute in: pace uses one full day, so 9 credits last 9 days.
    assert projection["runout_at"] == NOW + 9 * DAY
    assert projection["daily_average"] == pytest.approx(1.0)


def test_usage_sql_uses_integer_day_buckets_on_postgresql():
    from sqlalchemy.dialects import postgresql

    records = credits.billing_records(start_time=0, end_time=DAY, user_ids=["alice"])
    statement = str(sa.select((records.c.created_at - 0) // DAY).compile(dialect=postgresql.dialect()))
    assert "CAST" not in statement.split("FROM")[0]
    assert "/" in statement.split("FROM")[0]


def test_ledger_has_a_user_time_index():
    names = {index.name: [c.name for c in index.columns] for index in credits.CreditLog.__table__.indexes}
    assert names["ix_credit_log_user_created_at"] == ["user_id", "created_at"]


# --------------------------------------------------------------------------
# Suggestions
# --------------------------------------------------------------------------


def test_suggestions_are_ordered_deterministic_and_localized(ledger):
    kwargs = dict(user_id="alice", subscription=_sub(), balance=Decimal("3.8"), reset_cards=2, now=NOW)
    en = usage.build_usage_report(**kwargs, lang="en-US")["suggestions"]
    zh = usage.build_usage_report(**kwargs, lang="zh-CN")["suggestions"]
    assert usage.build_usage_report(**kwargs, lang="en-US")["suggestions"] == en

    codes = [item["code"] for item in en]
    assert codes == [
        "projected_early_exhaustion", "reset_card_available", "top_model_share",
        "cheaper_alternative", "pace_faster",
    ]
    assert [item["code"] for item in zh] == codes
    assert en[2]["message"] == "97% of this period's spend comes from GPT Big."
    assert zh[2]["message"] == "本期 97% 的花费来自 GPT Big。"
    assert "Mini" in en[3]["message"] and "20x cheaper" in en[3]["message"]
    assert "约便宜 20 倍" in zh[3]["message"]
    assert "2 张重置卡" in zh[1]["message"] and "满额 10" in zh[1]["message"]
    assert en[1]["params"] == {"reset_cards": 2, "quota": 10.0}


def test_cheaper_alternative_requires_model_access(ledger):
    report = usage.build_usage_report(
        user_id="alice", subscription=_sub(), balance=Decimal("3.8"), reset_cards=0, now=NOW,
        lang="en", allowed_model_ids=["gpt-big"],
    )
    assert "cheaper_alternative" not in [item["code"] for item in report["suggestions"]]


def test_healthy_usage_reports_on_track_and_no_card_hint(ledger):
    report = usage.build_usage_report(
        user_id="alice", subscription=_sub(balance_reset_credit=Decimal("500")),
        balance=Decimal("490"), reset_cards=3, now=NOW, lang="en",
    )
    codes = [item["code"] for item in report["suggestions"]]
    assert "projected_early_exhaustion" not in codes
    assert "reset_card_available" not in codes
    assert codes[-1] == "on_track"


def test_exhausted_balance_and_empty_period():
    current = {"start": NOW - DAY, "end": NOW + DAY, "_cost": Decimal("0"), "_models": []}
    previous = {"start": NOW - 3 * DAY, "end": NOW - DAY, "_cost": Decimal("0"), "_models": []}
    projection = usage.project_window(current, now=NOW, balance=Decimal("0"), basis="subscription")
    items = usage.build_suggestions(
        current=current, previous=previous, projection=projection, balance=Decimal("0"),
        quota=Decimal("8"), reset_cards=1, active=True, tz_name="Asia/Shanghai", lang="zh", now=NOW,
    )
    assert [item["code"] for item in items] == ["balance_exhausted", "reset_card_available", "no_usage"]
    assert items[0]["level"] == "warning"


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------


def test_usage_endpoints_for_self_and_admin(ledger, monkeypatch):
    with ledger() as db:
        db.add(subscriptions.UserSubscription(**{
            **_sub().model_dump(), "id": "sub-alice", "updated_at": ANCHOR, "created_at": ANCHOR,
        }))
        db.add(credits.Credit(id="c-alice", user_id="alice", credit=Decimal("3.8"), reset_cards=1,
                              updated_at=ANCHOR, created_at=ANCHOR))
        db.commit()
    monkeypatch.setattr(routes, "_epoch_now", lambda: NOW)
    monkeypatch.setattr(routes, "_allowed_model_ids", lambda request, user: None)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_verified_user] = lambda: SimpleNamespace(id="bob", role="user")
    app.dependency_overrides[routes.get_admin_user] = lambda: SimpleNamespace(id="admin", role="admin")
    with TestClient(app) as client:
        mine = client.get("/me/usage", headers={"X-WebUI-Lang": "zh-CN"})
        assert mine.status_code == 200
        body = mine.json()
        # bob has no subscription: calendar month, only his own charge.
        assert body["basis"] == "calendar_month" and body["quota"] is None
        assert body["current"]["requests"] == 1 and body["current"]["total_cost"] == pytest.approx(5.0)

        admin = client.get("/alice/usage").json()
        assert admin["basis"] == "subscription" and admin["reset_cards"] == 1
        assert admin["balance"] == pytest.approx(3.8) and admin["current"]["requests"] == 10
        assert client.get("/nobody/usage").status_code == 404


def test_calendar_days_split_midnight_and_period_boundary(ledger):
    with ledger() as db:
        db.add_all([
            _charge("before-midnight", "alice", "mini", 1, ANCHOR + 18 * 3600 - 1),
            _charge("at-midnight", "alice", "mini", 2, ANCHOR + 18 * 3600),
            _charge("before-period", "alice", "mini", 3, ANCHOR - 1),
            _charge("at-period", "alice", "mini", 4, ANCHOR),
        ])
        db.commit()
    report = usage.build_usage_report(user_id="alice", subscription=_sub(), balance=Decimal("0"), reset_cards=0, now=NOW)
    days = report["current"]["by_day"]
    assert days[0]["cost"] == 7
    assert days[1]["cost"] == 4
    assert days[0]["end"] == days[1]["start"] == ANCHOR + 18 * 3600
    assert report["previous"]["by_day"][-1]["cost"] == 3
    assert report["previous"]["by_day"][-1]["end"] == days[0]["start"]


@pytest.mark.parametrize("date,hours", [("2026-03-08", 23), ("2026-11-01", 25)])
def test_calendar_buckets_follow_dst(date, hours):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    start = datetime.fromisoformat(date).replace(tzinfo=ZoneInfo("America/Los_Angeles"))
    end = start + timedelta(days=2)
    buckets = usage.calendar_buckets((int(start.timestamp()), int(end.timestamp())), "America/Los_Angeles")
    assert len(buckets) == 2
    assert buckets[0][1] - buckets[0][0] == hours * 3600
    assert buckets[0][1] == buckets[1][0]
    assert buckets[1][1] - buckets[1][0] == 86400


def test_calendar_month_has_its_own_day_count(ledger):
    report = usage.build_usage_report(user_id="alice", subscription=_sub(), balance=Decimal("0"), reset_cards=0, now=NOW, basis="calendar_month")
    assert len(report["current"]["by_day"]) == 30
    assert len(report["previous"]["by_day"]) == 31
    assert report["previous"]["by_day"][-1]["end"] == report["current"]["by_day"][0]["start"]


def test_image_totals_count_returned_images_not_requests(ledger):
    with ledger() as db:
        receipt = _charge('images-counted', 'alice', 'gpt-image-2.5-flare', 0.5, ANCHOR + 80)
        receipt.detail['usage']['image_count'] = 3
        db.add(receipt)
        db.commit()
    report = usage.build_usage_report(user_id='alice', subscription=_sub(), balance=Decimal('3'), reset_cards=0, now=NOW)
    assert report['current']['images'] == 3
    assert sum(day['tokens'] for day in report['current']['by_day']) == report['current']['tokens']
    assert report['previous']['images'] == 0


def test_legacy_images_without_counts_are_unknown_not_zero(ledger):
    with ledger() as db:
        db.add(_charge('legacy-image', 'alice', 'nano-banana-2.1', 0.6, ANCHOR + 80))
        db.commit()
    report = usage.build_usage_report(user_id='alice', subscription=_sub(), balance=Decimal('3'), reset_cards=0, now=NOW)
    assert report['current']['images'] is None


def test_each_model_metric_ranks_before_folding_and_keeps_totals():
    rows = [{
        "day": 0, "model_id": f"model-{index:02d}", "model_name": f"Model {index}",
        "requests": index + 1, "cost": Decimal(20 - index), "tokens": 1000 if index == 12 else index,
    } for index in range(13)]
    report = usage.summarize_window(rows, (ANCHOR, ANCHOR + DAY), origin=ANCHOR, tz_name="Asia/Shanghai")
    assert report["by_model"][0]["id"] == "model-00"
    assert not any(model["id"] == "model-12" for model in report["by_model"])
    for scope in (report, report["by_day"][0]):
        for metric in ("tokens", "requests"):
            models = scope["by_model_metrics"][metric]
            assert models[0]["id"] == "model-12"
            assert models[-1]["other"] is True
            assert len(models) == usage.MAX_MODELS
            assert sum(model[metric] for model in models) == sum(row[metric] for row in rows)
            assert sum(model["cost"] for model in models) == sum(row["cost"] for row in rows)


def test_tool_usage_uses_settled_receipt_prices_and_local_days(ledger):
    with ledger() as db:
        db.add_all([
            _charge("search-a", "alice", "deepseek-search", 0.01, ANCHOR + DAY, usage={"total_tokens": 7}),
            _charge("search-b", "alice", "web_search", 0.03, ANCHOR + DAY, usage={"total_tokens": 8}),
            _charge("fetch-free", "alice", "web_fetch", 0, ANCHOR + DAY, usage={"total_tokens": 2}),
            _charge("research", "alice", "web_research", 0.08, ANCHOR + 2 * DAY),
            _charge("image", "alice", "gpt-image-2.5-flare", 0.5, ANCHOR + 2 * DAY, usage={"image_count": 3, "total_tokens": 100}),
            _charge("previous-fetch", "alice", "web_fetch", 0.02, ANCHOR - DAY),
            _charge("bob-search", "bob", "web_search", 9, ANCHOR + DAY),
        ])
        db.commit()
    report = usage.build_usage_report(user_id="alice", subscription=_sub(), balance=Decimal("1"), reset_cards=0, now=NOW)
    tools = {tool["id"]: tool for tool in report["current"]["by_tool"]}
    assert tools == {
        "web_search": {"id": "web_search", "requests": 2, "cost": 0.04},
        "web_fetch": {"id": "web_fetch", "requests": 1, "cost": 0},
        "web_research": {"id": "web_research", "requests": 1, "cost": 0.08},
        "image": {"id": "image", "requests": 1, "cost": 0.5},
    }
    assert {tool["id"] for tool in report["current"]["by_day"][1]["by_tool"]} == {"web_search", "web_fetch"}
    assert {tool["id"] for tool in report["current"]["by_day"][2]["by_tool"]} == {"web_research", "image"}
    assert report["current"]["by_day"][3]["by_tool"] == []
    assert report["previous"]["by_tool"] == [{"id": "web_fetch", "requests": 1, "cost": 0.02}]
    assert report["current"]["images"] == 3
    # Tool receipts can carry provider tokens; both average operands exclude them.
    assert report["current"]["token_requests"] == 10
    assert report["current"]["token_request_tokens"] == 150
    assert report["current"]["by_day"][1]["token_requests"] == 2
    assert report["current"]["by_day"][1]["token_request_tokens"] == 30


def test_tool_classification_preserves_receipt_metadata_across_aliases(ledger, monkeypatch):
    from open_webui.utils import conversation_analytics

    monkeypatch.setattr(conversation_analytics, "analytics_model_catalog", lambda db: (
        {"deepseek-search": "custom-search", "custom-image": "canonical-image"}, {},
    ))
    with ledger() as db:
        db.add(Model(id="custom-image", meta={"capabilities": {"is_image_model": True}}))
        db.add_all([
            _charge("aliased-search", "alice", "deepseek-search", 0.12, ANCHOR + DAY),
            _charge("metadata-fetch", "alice", "service-v2", 0.07, ANCHOR + DAY, usage={
                "web_tool_billing": {"tool": "fetch"}, "total_tokens": 20,
            }),
            _charge("catalog-image", "alice", "custom-image", 0.8, ANCHOR + DAY),
            _charge("route-image", "alice", "retired-image", 0.9, ANCHOR + DAY, usage={
                "wanglab_credit_api_path": "/api/v1/agents/relay/images", "total_tokens": 200,
            }),
        ])
        db.commit()
    report = usage.build_usage_report(user_id="alice", subscription=_sub(), balance=Decimal("1"), reset_cards=0, now=NOW)
    assert {tool["id"]: (tool["requests"], tool["cost"]) for tool in report["current"]["by_tool"]} == {
        "web_search": (1, 0.12), "web_fetch": (1, 0.07), "image": (2, 1.7),
    }
    assert report["current"]["images"] is None
    assert report["current"]["token_requests"] == 10
    assert report["current"]["token_request_tokens"] == 150
