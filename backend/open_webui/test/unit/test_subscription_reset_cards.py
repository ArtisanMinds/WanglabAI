"""Reset cards (one counter expiring with the period) and the admin "set end date" option."""

import importlib.util
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from open_webui.internal import db as internal_db
from open_webui.models import credits, subscriptions, users
from open_webui.routers import subscriptions as routes
from open_webui.utils import subscription_balance_worker as worker
from open_webui.utils import subscription_schedule as schedule
from open_webui.utils import user_tags

DAY = 86400
# 2026-09-16 06:00 Asia/Shanghai: a balance boundary.
ANCHOR = 1_789_545_600 - 10 * 3600
NOW = ANCHOR + 5 * DAY + 3600
PERIOD_START = ANCHOR + 5 * DAY


@pytest.fixture
def db_env(tmp_path, monkeypatch):
    engine = sa.create_engine(
        f"sqlite:///{tmp_path / 'cards.db'}", connect_args={"check_same_thread": False, "timeout": 30}
    )
    for model in (
        users.User, credits.Credit, credits.CreditLog, subscriptions.UserSubscription,
        subscriptions.SubscriptionEvent,
        subscriptions.SubscriptionAdminOperation,
    ):
        model.__table__.create(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def get_db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    @contextmanager
    def get_db_context(db=None, *args, **kwargs):
        if db is not None:
            yield db
        else:
            with get_db() as session:
                yield session

    for module in (subscriptions, credits, worker, routes, internal_db):
        monkeypatch.setattr(module, "get_db", get_db)
    monkeypatch.setattr(users, "get_db_context", get_db_context)

    with get_db() as db:
        for user_id, tags in (
            ("alice", "王乾乾课题组"), ("bob", "其他组, 王乾乾课题组"), ("carol", "王乾乾课题组2"),
            ("dave", None), ("gone", "王乾乾课题组"),
        ):
            db.add(users.User(
                id=user_id, name=user_id, email=f"{user_id}@example.test", role="user",
                user_tags=tags, created_at=ANCHOR, updated_at=ANCHOR, last_active_at=ANCHOR,
            ))
        db.commit()
        db.query(users.User).filter_by(id="gone").delete()
        db.commit()
    yield SimpleNamespace(engine=engine, get_db=get_db)
    engine.dispose()


def _subscription(get_db, user_id="alice", *, per_period=0, granted_at=PERIOD_START, last_at=PERIOD_START,
                  interval=1, ends_at=NOW + 20 * DAY, plan="subscription", credit="3",
                  reset_credit="10", anchor=ANCHOR, cards=0, permanent=0):
    with get_db() as db:
        db.add(subscriptions.UserSubscription(
            id=f"sub-{user_id}", user_id=user_id, plan=plan, starts_at=ANCHOR - DAY, ends_at=ends_at,
            timezone="Asia/Shanghai", balance_reset_interval_days=interval,
            balance_reset_anchor_at=anchor, balance_reset_credit=Decimal(reset_credit),
            balance_reset_last_at=last_at, balance_reset_mode="reset_to",
            reset_cards_per_period=per_period, reset_cards_granted_at=granted_at,
            updated_at=ANCHOR, created_at=ANCHOR,
        ))
        db.add(credits.Credit(
            id=f"credit-{user_id}", user_id=user_id, credit=Decimal(credit), reset_cards=cards,
            permanent_reset_cards=permanent,
            updated_at=ANCHOR, created_at=ANCHOR,
        ))
        db.commit()


def _row(get_db, model, user_id):
    with get_db() as db:
        return db.query(model).filter_by(user_id=user_id).one()


def _cards(get_db, user_id="alice"):
    with get_db() as db:
        return db.query(credits.Credit.reset_cards).filter_by(user_id=user_id).scalar()


def _set_cards(get_db, user_id="alice", cards=0, credit=None):
    values = {"reset_cards": cards}
    if credit is not None:
        values["credit"] = Decimal(credit)
    with get_db() as db:
        db.query(credits.Credit).filter_by(user_id=user_id).update(values)
        db.commit()


def _events(get_db, user_id, action=None):
    with get_db() as db:
        q = db.query(subscriptions.SubscriptionEvent).filter_by(user_id=user_id)
        if action:
            q = q.filter_by(action=action)
        return q.order_by(subscriptions.SubscriptionEvent.created_at).all()


def _logs(get_db, user_id="alice"):
    with get_db() as db:
        return db.query(credits.CreditLog).filter_by(user_id=user_id).all()


def _cycle(sub):
    return (sub.balance_reset_anchor_at, sub.balance_reset_last_at, sub.starts_at, sub.ends_at,
            sub.balance_reset_interval_days)


@pytest.fixture
def client(db_env, monkeypatch):
    clock = {"now": NOW}
    monkeypatch.setattr(routes, "_epoch_now", lambda: clock["now"])
    monkeypatch.setattr(routes, "_allowed_model_ids", lambda request, user: None)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_admin_user] = lambda: SimpleNamespace(id="admin", role="admin", name="admin")
    app.dependency_overrides[routes.get_verified_user] = lambda: SimpleNamespace(id="alice", role="user", name="alice")
    with TestClient(app) as test_client:
        yield test_client, clock


# --------------------------------------------------------------------------
# Using a card
# --------------------------------------------------------------------------


def test_use_card_restores_quota_without_moving_the_cycle(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, credit="3", cards=2)
    before = _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice"))
    status_before = test_client.get("/me").json()
    assert status_before["reset_cards"] == 2
    # Every card expires with the current period (the next 06:00 reset).
    assert status_before["reset_cards_expires_at"] == PERIOD_START + DAY

    response = test_client.post("/me/reset-card/use")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reset_cards"] == 1
    assert body["balance_reset"]["next_reset_at"] == status_before["balance_reset"]["next_reset_at"]
    assert body["balance_reset"]["period_start_at"] == status_before["balance_reset"]["period_start_at"]
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("10")
    assert _cards(db_env.get_db) == 1
    assert _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice")) == before

    (log,) = _logs(db_env.get_db)
    params = log.detail["api_params"]
    assert log.credit == Decimal("10") and log.detail["desc"] == "subscription: reset card"
    assert params["reason"] == "subscription_reset_card"
    assert params["credit_before"] == "3.000000000000"
    assert (params["reset_cards_before"], params["reset_cards_after"]) == (2, 1)
    (used,) = _events(db_env.get_db, "alice", "reset_card_used")
    assert used.old["reset_cards"] == 2 and used.new["reset_cards"] == 1
    assert used.new["expires_at"] == PERIOD_START + DAY

    # The scheduled reset still runs at the next boundary.
    next_reset = status_before["balance_reset"]["next_reset_at"]
    assert worker.reconcile_subscription_balance_once(next_reset)["reset_count"] == 1
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").balance_reset_last_at == next_reset


@pytest.mark.parametrize("setup,code,fragment", [
    ({"cards": 0}, 400, "No reset card"),
    ({"cards": 1, "credit": "10"}, 400, "full quota"),
    ({"cards": 1, "credit": "12"}, 400, "full quota"),
    ({"cards": 1, "ends_at": NOW - 1}, 400, "not active"),
    ({"cards": 1, "last_at": ANCHOR + 4 * DAY}, 409, "automatic update"),
])
def test_use_card_is_refused_without_spending(db_env, client, setup, code, fragment):
    test_client, _ = client
    _subscription(db_env.get_db, **setup)
    response = test_client.post("/me/reset-card/use")
    assert response.status_code == code
    assert fragment in response.json()["detail"]
    assert _cards(db_env.get_db) == setup["cards"]
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal(setup.get("credit", "3"))
    assert _events(db_env.get_db, "alice", "reset_card_used") == []
    assert _logs(db_env.get_db) == []


def test_concurrent_clicks_spend_one_card(db_env):
    _subscription(db_env.get_db, credit="1", cards=3)
    barrier = threading.Barrier(8)
    detail = credits.SetCreditFormDetail(api_params={"reason": "subscription_reset_card"})

    def click(_):
        barrier.wait()
        return subscriptions.ResetCards.use_card("alice", Decimal("10"), detail)["status"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(click, range(8)))

    assert statuses.count("ok") == 1
    assert set(statuses) <= {"ok", "full"}
    assert _cards(db_env.get_db) == 2
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("10")
    assert len(_logs(db_env.get_db)) == 1


def test_guarded_update_loses_a_race_after_the_read(db_env):
    """A concurrent spend between the read and the write must not double spend."""
    _subscription(db_env.get_db, credit="1", cards=1)
    fired = []

    @sa.event.listens_for(db_env.engine, "before_cursor_execute")
    def interleave(conn, cursor, statement, params, context, many):
        if statement.startswith("UPDATE credit SET") and not fired:
            fired.append(True)
            with db_env.engine.begin() as other:
                other.execute(sa.text("UPDATE credit SET reset_cards = 0"))

    result = subscriptions.ResetCards.use_card("alice", Decimal("10"), credits.SetCreditFormDetail())
    sa.event.remove(db_env.engine, "before_cursor_execute", interleave)

    assert fired and result["status"] == "no_card"
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("1")
    assert _logs(db_env.get_db) == []


def test_spend_locks_the_wallet_row_on_postgresql():
    from sqlalchemy.dialects import postgresql

    statement = sa.select(credits.Credit.credit, credits.Credit.reset_cards).where(
        credits.Credit.user_id == "alice"
    ).with_for_update()
    assert "FOR UPDATE" in str(statement.compile(dialect=postgresql.dialect()))


# --------------------------------------------------------------------------
# Period start: the counter is replaced, never added to
# --------------------------------------------------------------------------


def test_period_start_replaces_the_counter(db_env):
    # 5 cards left over (period cards plus admin cards) from the last period.
    _subscription(db_env.get_db, per_period=2, granted_at=ANCHOR + 4 * DAY, last_at=ANCHOR + 4 * DAY, cards=5)
    first = worker.reconcile_subscription_balance_once(NOW)
    second = worker.reconcile_subscription_balance_once(NOW + 60)

    assert first["card_grant_count"] == 1 and second["card_grant_count"] == 0
    assert _cards(db_env.get_db) == 2
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert sub.reset_cards_granted_at == PERIOD_START
    assert sub.balance_reset_anchor_at == ANCHOR and sub.balance_reset_last_at == PERIOD_START
    (granted,) = _events(db_env.get_db, "alice", "reset_cards_granted")
    assert granted.old == {"reset_cards": 5}
    assert (granted.new["reset_cards"], granted.new["source"], granted.new["expires_at"]) == (
        2, "period", PERIOD_START + DAY,
    )

    # Spend one; the next period sets 2 again instead of 1 + 2.
    _set_cards(db_env.get_db, cards=1)
    assert worker.reconcile_subscription_balance_once(NOW + DAY)["card_grant_count"] == 1
    assert _cards(db_env.get_db) == 2


def test_period_start_with_zero_per_period_expires_leftover_cards(db_env):
    _subscription(db_env.get_db, per_period=0, granted_at=ANCHOR + 4 * DAY, last_at=ANCHOR + 4 * DAY, cards=3)
    assert worker.reconcile_subscription_balance_once(NOW)["card_grant_count"] == 0
    assert _cards(db_env.get_db) == 0
    (event,) = _events(db_env.get_db, "alice", "reset_cards_granted")
    assert event.old == {"reset_cards": 3} and event.new["reset_cards"] == 0
    # Nothing to record when there was nothing to replace.
    worker.reconcile_subscription_balance_once(NOW + DAY)
    assert len(_events(db_env.get_db, "alice", "reset_cards_granted")) == 1


def test_period_start_is_idempotent_across_concurrent_workers(db_env):
    _subscription(db_env.get_db, per_period=3, granted_at=ANCHOR, last_at=ANCHOR, cards=1)
    barrier = threading.Barrier(6)

    def run(_):
        barrier.wait()
        return worker.reconcile_subscription_balance_once(NOW)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run, range(6)))

    assert sum(result["card_grant_count"] for result in results) == 1
    assert sum(result["reset_count"] for result in results) == 1
    assert _cards(db_env.get_db) == 3
    assert len(_events(db_env.get_db, "alice", "reset_cards_granted")) == 1


def test_period_start_still_runs_after_a_manual_balance_reset(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, per_period=1, granted_at=ANCHOR + 4 * DAY, last_at=ANCHOR + 4 * DAY)
    assert test_client.post("/alice/balance/reset").status_code == 200
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert sub.balance_reset_last_at == PERIOD_START and sub.balance_reset_anchor_at == ANCHOR

    result = worker.reconcile_subscription_balance_once(NOW)
    assert result["reset_count"] == 0 and result["card_grant_count"] == 1
    assert _cards(db_env.get_db) == 1


def test_manual_balance_reset_never_moves_the_marker_back(db_env, client):
    test_client, _ = client
    future = ANCHOR + 9 * DAY  # trial -> paid keeps the reset marker on a future anchor
    _subscription(db_env.get_db, last_at=future)
    assert test_client.post("/alice/balance/reset").status_code == 200
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").balance_reset_last_at == future


# --------------------------------------------------------------------------
# Admin: set-up, policy, grants
# --------------------------------------------------------------------------


def test_new_subscription_sets_the_count_now_and_the_worker_does_not_repeat(db_env, client):
    test_client, _ = client
    response = test_client.post("/dave/extend", json={"days": 90, "plan": "subscription", "reset_cards_per_period": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "dave")
    assert body["reset_cards"] == 2
    assert body["reset_cards_expires_at"] == sub.balance_reset_anchor_at + 30 * DAY
    assert sub.reset_cards_per_period == 2
    assert sub.reset_cards_granted_at == sub.balance_reset_last_at == sub.balance_reset_anchor_at

    anchor = sub.balance_reset_anchor_at
    _set_cards(db_env.get_db, "dave", cards=1)
    assert worker.reconcile_subscription_balance_once(anchor + 60)["card_grant_count"] == 0
    assert _cards(db_env.get_db, "dave") == 1
    assert worker.reconcile_subscription_balance_once(anchor + 30 * DAY)["card_grant_count"] == 1
    assert _cards(db_env.get_db, "dave") == 2


def test_extending_without_the_field_keeps_the_count_and_the_cards(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, per_period=2, granted_at=ANCHOR, last_at=ANCHOR, interval=30, cards=2)
    before = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert test_client.post("/alice/extend", json={"days": 30}).status_code == 200
    after = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert after.reset_cards_per_period == 2
    assert after.reset_cards_granted_at == before.reset_cards_granted_at
    assert after.balance_reset_anchor_at == before.balance_reset_anchor_at
    assert _cards(db_env.get_db) == 2


def test_policy_change_applies_from_the_next_period(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, per_period=0, cards=1)
    cycle = _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice"))

    response = test_client.post("/alice/reset-cards/policy", json={"reset_cards_per_period": 3})
    assert response.status_code == 200
    assert response.json()["subscription"]["reset_cards_per_period"] == 3
    assert response.json()["reset_cards"] == 1
    assert _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice")) == cycle
    assert worker.reconcile_subscription_balance_once(NOW)["card_grant_count"] == 0
    assert worker.reconcile_subscription_balance_once(NOW + DAY)["card_grant_count"] == 1
    assert _cards(db_env.get_db) == 3
    (event,) = _events(db_env.get_db, "alice", "reset_cards_policy_updated")
    assert event.old == {"reset_cards_per_period": 0}
    assert test_client.post("/alice/reset-cards/policy", json={"reset_cards_per_period": 101}).status_code == 422


def test_admin_grant_adds_to_the_count_and_expires_with_the_period(db_env, client):
    test_client, clock = client
    _subscription(db_env.get_db, credit="4", cards=1, per_period=1)
    cycle = _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice"))

    response = test_client.post("/alice/reset-cards", json={"count": 3, "note": "bonus"})
    assert response.status_code == 200, response.text
    assert response.json()["reset_cards"] == 4
    assert response.json()["reset_cards_expires_at"] == PERIOD_START + DAY
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("4")
    assert _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice")) == cycle
    (event,) = _events(db_env.get_db, "alice", "reset_cards_granted")
    assert event.old == {"reset_cards": 1} and event.note == "bonus" and event.admin_id == "admin"
    assert (event.new["reset_cards"], event.new["count"], event.new["source"], event.new["expires_at"]) == (
        4, 3, "manual", PERIOD_START + DAY,
    )

    # At the next period start the admin cards expire with the period cards.
    worker.reconcile_subscription_balance_once(PERIOD_START + DAY)
    assert _cards(db_env.get_db) == 1

    assert test_client.post("/alice/reset-cards", json={"count": 0}).status_code == 422
    assert test_client.post("/alice/reset-cards", json={"count": 1001}).status_code == 422
    assert test_client.post("/nobody/reset-cards", json={"count": 1}).status_code == 404


def test_admin_grant_needs_an_active_subscription(db_env, client):
    test_client, _ = client
    response = test_client.post("/dave/reset-cards", json={"count": 1})
    assert response.status_code == 400 and "no active subscription" in response.json()["detail"]
    _subscription(db_env.get_db, "bob", ends_at=NOW - 1)
    assert test_client.post("/bob/reset-cards", json={"count": 1}).status_code == 400
    assert _cards(db_env.get_db, "bob") == 0
    assert _events(db_env.get_db, "bob", "reset_cards_granted") == []


def test_admin_grant_in_the_pending_window_is_not_wiped_by_the_period_start(db_env, client):
    """Grant lands before the worker reaches the new period: the replace runs first."""
    test_client, _ = client
    _subscription(db_env.get_db, per_period=1, granted_at=ANCHOR + 4 * DAY, last_at=ANCHOR + 4 * DAY, cards=5)
    response = test_client.post("/alice/reset-cards", json={"count": 2})
    assert response.status_code == 200 and response.json()["reset_cards"] == 3
    worker.reconcile_subscription_balance_once(NOW)
    assert _cards(db_env.get_db) == 3


def test_subscription_end_and_renewal_reset_the_counter(db_env, client):
    test_client, clock = client
    _subscription(db_env.get_db, per_period=1, cards=3)
    _subscription(db_env.get_db, "bob", per_period=1, cards=2, ends_at=NOW + 60)

    assert test_client.post("/alice/expire").status_code == 200
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("0")
    assert _cards(db_env.get_db) == 0
    assert test_client.get("/me").json()["reset_cards"] == 0

    # Natural expiry: the worker clears the counter with the balance.
    worker.reconcile_subscription_balance_once(NOW + 61)
    assert _cards(db_env.get_db, "bob") == 0

    clock["now"] = NOW + 120
    renewed = test_client.post("/alice/extend", json={"days": 30, "plan": "subscription"})
    assert renewed.status_code == 200
    assert renewed.json()["reset_cards"] == 1


def test_cards_expire_with_the_subscription_when_it_ends_first(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=1, ends_at=NOW + 600)
    body = test_client.get("/me").json()
    assert body["reset_cards"] == 1 and body["reset_cards_expires_at"] == NOW + 600


def test_upsert_without_the_field_preserves_the_count(db_env):
    _subscription(db_env.get_db, per_period=4)
    subscriptions.UserSubscriptions.upsert_subscription(
        user_id="alice", plan="subscription", starts_at=ANCHOR, ends_at=NOW + DAY,
    )
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").reset_cards_per_period == 4
    subscriptions.UserSubscriptions.upsert_subscription(
        user_id="alice", plan="subscription", starts_at=ANCHOR, ends_at=NOW + DAY, reset_cards_per_period=1,
    )
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").reset_cards_per_period == 1


# --------------------------------------------------------------------------
# Batch by 分组 (user_tags)
# --------------------------------------------------------------------------


def test_user_tag_matching_is_exact():
    assert user_tags.has_user_tag("王乾乾课题组", "王乾乾课题组")
    assert user_tags.has_user_tag("其他组, 王乾乾课题组", "王乾乾课题组")
    assert user_tags.has_user_tag("a；王乾乾课题组/b", " 王乾乾课题组 ")
    assert not user_tags.has_user_tag("王乾乾课题组2", "王乾乾课题组")
    assert not user_tags.has_user_tag("abc", "a_c")
    assert not user_tags.has_user_tag(None, "王乾乾课题组")
    assert not user_tags.has_user_tag("x", "")


def test_preview_then_grant_by_user_tag_skips_users_without_an_active_subscription(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, "alice", cards=1)
    preview = test_client.post("/admin/user-tags/preview", json={"tag": "王乾乾课题组"}).json()
    assert preview["count"] == 2 and preview["subscribed_count"] == 1 and preview["active_count"] == 1
    assert [(u["id"], u["subscription_status"]) for u in preview["users"]] == [("alice", "active"), ("bob", "none")]
    assert [u["id"] for u in preview["skipped_users"]] == ["bob"] and preview["skipped_count"] == 1
    assert test_client.post("/admin/user-tags/preview", json={"tag": "%"}).json()["count"] == 0

    form = {"tag": "王乾乾课题组", "count": 2, "note": "开学", "expected_users": 3}
    stale = test_client.post("/admin/user-tags/reset-cards", json=form)
    assert stale.status_code == 409 and _cards(db_env.get_db) == 1

    response = test_client.post("/admin/user-tags/reset-cards", json={**form, "expected_users": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["granted_users"], body["skipped_count"]) == (1, 1)
    assert [u["name"] for u in body["skipped_users"]] == ["bob"]
    assert _cards(db_env.get_db) == 3
    assert _events(db_env.get_db, "bob", "reset_cards_granted") == []
    (event,) = _events(db_env.get_db, "alice", "reset_cards_granted")
    assert event.new["user_tag"] == "王乾乾课题组" and event.note == "开学"
    assert event.new["expires_at"] == PERIOD_START + DAY


def test_policy_by_user_tag_updates_every_subscription_in_the_group(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, "alice")
    _subscription(db_env.get_db, "bob", ends_at=NOW - DAY)
    _subscription(db_env.get_db, "carol")
    response = test_client.post(
        "/admin/user-tags/reset-cards/policy", json={"tag": "王乾乾课题组", "reset_cards_per_period": 1}
    )
    assert response.status_code == 200
    assert response.json() == {
        "tag": "王乾乾课题组", "reset_cards_per_period": 1,
        "matched_users": 2, "subscribed_users": 2, "updated_users": 2,
    }
    rows = {uid: _row(db_env.get_db, subscriptions.UserSubscription, uid) for uid in ("alice", "bob", "carol")}
    assert [rows[uid].reset_cards_per_period for uid in ("alice", "bob", "carol")] == [1, 1, 0]
    assert _cards(db_env.get_db) == 0  # from the next period on


def _load_ops_script():
    path = Path(__file__).resolve().parents[4] / "wangh/deploy/ops/set-group-reset-cards.py"
    spec = importlib.util.spec_from_file_location("set_group_reset_cards", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ops_script_dry_run_then_apply(db_env, monkeypatch, capsys):
    script = _load_ops_script()
    monkeypatch.setattr(script.time, "time", lambda: NOW)
    _subscription(db_env.get_db, "alice")
    _subscription(db_env.get_db, "bob", ends_at=NOW - DAY)
    _subscription(db_env.get_db, "carol")

    assert script.main([]) == 0
    out = capsys.readouterr().out
    assert "2 users, 1 active subscriptions, 1 need reset_cards_per_period=1" in out
    assert "dry run" in out
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").reset_cards_per_period == 0

    assert script.main(["--apply"]) == 0
    assert "applied: 1 subscriptions updated" in capsys.readouterr().out
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").reset_cards_per_period == 1
    assert _row(db_env.get_db, subscriptions.UserSubscription, "bob").reset_cards_per_period == 0
    assert _row(db_env.get_db, subscriptions.UserSubscription, "carol").reset_cards_per_period == 0
    assert script.main(["--apply"]) == 0
    assert "applied: 0 subscriptions updated" in capsys.readouterr().out
    # The next period start gives alice her card.
    worker.reconcile_subscription_balance_once(PERIOD_START + DAY)
    assert _cards(db_env.get_db) == 1


# --------------------------------------------------------------------------
# Admin "set end date": re-anchor backward from the end
# --------------------------------------------------------------------------

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _at(text):
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=SHANGHAI).timestamp())


def _paid(get_db, user_id="alice", **kwargs):
    # A 30-day paid subscription whose current period started at ANCHOR.
    defaults = dict(interval=30, last_at=ANCHOR, granted_at=ANCHOR, ends_at=ANCHOR + 60 * DAY, credit="7")
    _subscription(get_db, user_id, **{**defaults, **kwargs})


@pytest.mark.parametrize("ends_on,anchor,next_reset,days_left,from_now", [
    ("2026-12-01", "2026-09-02 06:00", "2026-10-02 06:00", 11, 71),
    ("2026-10-10", "2026-09-10 06:00", None, 19, 19),
    ("2029-06-30", "2026-09-14 06:00", "2026-10-14 06:00", 23, 1013),
    ("2099-12-31", "2026-08-26 06:00", "2026-09-25 06:00", 4, 26764),
])
def test_end_date_reanchor_math(ends_on, anchor, next_reset, days_left, from_now):
    ends_at = schedule.end_date_to_epoch(ends_on)
    assert ends_at == _at(f"{ends_on} 06:00")
    plan = schedule.compute_end_date_schedule(ends_at, NOW, 30)
    assert plan["anchor_at"] == _at(anchor) <= NOW < plan["period_end_at"]
    assert (ends_at - plan["anchor_at"]) % (30 * DAY) == 0
    assert plan["next_reset_at"] == (_at(next_reset) if next_reset else None)
    assert -(-(plan["period_end_at"] - NOW) // DAY) == days_left
    assert -(-(ends_at - NOW) // DAY) == from_now


def test_end_date_on_a_boundary_starts_the_period_now():
    plan = schedule.compute_end_date_schedule(NOW + 60 * DAY, NOW, 30)
    assert plan["anchor_at"] == NOW and plan["next_reset_at"] == NOW + 30 * DAY


def test_set_end_date_reanchors_without_a_reset_or_a_grant(db_env, client):
    test_client, _ = client
    _paid(db_env.get_db, per_period=1, cards=1)
    preview = test_client.post("/alice/end-date/preview", json={"ends_on": "2026-12-01"}).json()
    assert (preview["ends_at"], preview["anchor_at"], preview["next_reset_at"]) == (
        _at("2026-12-01 06:00"), _at("2026-09-02 06:00"), _at("2026-10-02 06:00"),
    )
    assert (preview["days_from_now"], preview["period_days_left"], preview["creates_period"]) == (71, 11, False)
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").ends_at == ANCHOR + 60 * DAY

    response = test_client.post("/alice/extend", json={"ends_on": "2026-12-01"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["balance_reset"]["next_reset_at"] == _at("2026-10-02 06:00")
    assert body["reset_cards"] == 1 and body["reset_cards_expires_at"] == _at("2026-10-02 06:00")
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert (sub.ends_at, sub.balance_reset_anchor_at) == (_at("2026-12-01 06:00"), _at("2026-09-02 06:00"))
    # The old markers already cover the new period start; they never move back.
    assert sub.balance_reset_last_at == ANCHOR and sub.reset_cards_granted_at == ANCHOR
    assert sub.starts_at == ANCHOR - DAY and sub.plan == "subscription"
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("7")

    # Run the worker right after the edit: nothing happens.
    result = worker.reconcile_subscription_balance_once(NOW)
    assert (result["reset_count"], result["card_grant_count"]) == (0, 0)
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("7") and _cards(db_env.get_db) == 1
    assert _logs(db_env.get_db) == []

    (event,) = _events(db_env.get_db, "alice", "end_date_set")
    assert event.admin_id == "admin"
    assert event.old["ends_at"] == ANCHOR + 60 * DAY and event.old["anchor_at"] == ANCHOR
    assert event.old["next_reset_at"] == ANCHOR + 30 * DAY
    assert (event.new["ends_at"], event.new["anchor_at"], event.new["next_reset_at"]) == (
        _at("2026-12-01 06:00"), _at("2026-09-02 06:00"), _at("2026-10-02 06:00"),
    )

    # The first new boundary resets as usual.
    assert worker.reconcile_subscription_balance_once(_at("2026-10-02 06:00"))["reset_count"] == 1


def test_set_end_date_can_shorten(db_env, client):
    test_client, _ = client
    _paid(db_env.get_db)
    response = test_client.post("/alice/extend", json={"ends_on": "2026-10-10"})
    assert response.status_code == 200, response.text
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert (sub.ends_at, sub.balance_reset_anchor_at) == (_at("2026-10-10 06:00"), _at("2026-09-10 06:00"))
    assert response.json()["balance_reset"]["next_reset_at"] is None
    assert worker.reconcile_subscription_balance_once(NOW)["reset_count"] == 0
    assert _row(db_env.get_db, credits.Credit, "alice").credit == Decimal("7")


def test_set_end_date_replaces_a_future_marker_of_the_old_schedule(db_env, client):
    """Trial -> paid kept the reset marker on a future anchor; the new schedule replaces it."""
    test_client, _ = client
    _paid(db_env.get_db, last_at=ANCHOR + 9 * DAY, granted_at=ANCHOR + 9 * DAY)
    assert test_client.post("/alice/extend", json={"ends_on": "2026-12-01"}).status_code == 200
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert sub.balance_reset_last_at == sub.reset_cards_granted_at == _at("2026-09-02 06:00")
    assert worker.reconcile_subscription_balance_once(NOW)["reset_count"] == 0
    assert worker.reconcile_subscription_balance_once(_at("2026-10-02 06:00"))["reset_count"] == 1


@pytest.mark.parametrize("payload,code", [
    ({"ends_on": "2026-09-21"}, 400),          # 06:00 today is already past (now is 07:00)
    ({"ends_on": "2025-01-01"}, 400),
    ({"ends_on": "2100-01-01"}, 400),
    ({"ends_on": "2026-12-01", "days": 30}, 422),
    ({"ends_on": "2026-12-01", "months": 1}, 422),
    ({"ends_on": "2026-02-30"}, 422),
    ({"ends_on": "20261201"}, 422),
])
def test_set_end_date_rejects_bad_input(db_env, client, payload, code):
    test_client, _ = client
    _paid(db_env.get_db)
    before = _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice"))
    assert test_client.post("/alice/extend", json=payload).status_code == code
    assert _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice")) == before
    assert _events(db_env.get_db, "alice", "end_date_set") == []


def test_set_end_date_without_an_active_subscription_creates_a_paid_one(db_env, client):
    test_client, _ = client
    preview = test_client.post("/dave/end-date/preview", json={"ends_on": "2029-06-30"}).json()
    assert preview["creates_period"] is True and preview["plan"] == "subscription"

    response = test_client.post("/dave/extend", json={"ends_on": "2029-06-30", "reset_cards_per_period": 1})
    assert response.status_code == 200, response.text
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "dave")
    assert (sub.plan, sub.ends_at, sub.balance_reset_anchor_at) == (
        "subscription", _at("2029-06-30 06:00"), _at("2026-09-14 06:00"),
    )
    assert sub.balance_reset_last_at == sub.reset_cards_granted_at == _at("2026-09-14 06:00")
    assert _row(db_env.get_db, credits.Credit, "dave").credit == Decimal("256")
    assert sub.reset_cards_per_period == 1 and _cards(db_env.get_db, "dave") == 1
    result = worker.reconcile_subscription_balance_once(NOW)
    assert (result["reset_count"], result["card_grant_count"]) == (0, 0)
    assert len(_events(db_env.get_db, "dave", "end_date_set")) == 1


def test_preset_extend_paths_are_unchanged(db_env, client):
    test_client, _ = client
    next_6am = ANCHOR + 6 * DAY  # now is 07:00, so the next 06:00 is tomorrow
    response = test_client.post("/dave/extend", json={"days": 30, "plan": "subscription"})
    assert response.status_code == 200
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "dave")
    assert (sub.ends_at, sub.balance_reset_anchor_at) == (next_6am + 30 * DAY, next_6am)

    _paid(db_env.get_db, ends_at=next_6am + 10 * DAY)
    test_client.post("/alice/extend", json={"months": 1, "upgrade_mode": "accumulate"})
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert (sub.ends_at, sub.balance_reset_anchor_at) == (next_6am + 40 * DAY, ANCHOR)
    test_client.post("/alice/extend", json={"days": 5, "upgrade_mode": "reset"})
    sub = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    assert (sub.ends_at, sub.balance_reset_anchor_at) == (next_6am + 5 * DAY, next_6am)
    assert _events(db_env.get_db, "alice", "end_date_set") == []
    assert test_client.post("/alice/extend", json={}).status_code == 422


def test_concurrent_end_date_edit_and_worker_never_reset(db_env, client):
    test_client, _ = client
    for attempt in range(6):
        user_id = "alice"
        with db_env.get_db() as db:
            db.query(subscriptions.UserSubscription).delete()
            db.query(credits.Credit).delete()
            db.query(credits.CreditLog).delete()
            db.commit()
        _paid(db_env.get_db, per_period=1, cards=1)
        barrier = threading.Barrier(3)

        def edit():
            barrier.wait()
            return test_client.post(f"/{user_id}/extend", json={"ends_on": "2029-06-30"}).status_code

        def run_worker():
            barrier.wait()
            return worker.reconcile_subscription_balance_once(NOW)

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(edit), pool.submit(run_worker), pool.submit(run_worker)]
            results = [future.result() for future in futures]

        assert results[0] == 200
        assert all(r["reset_count"] == 0 and r["card_grant_count"] == 0 for r in results[1:])
        after = worker.reconcile_subscription_balance_once(NOW + 60)
        assert (after["reset_count"], after["card_grant_count"]) == (0, 0), attempt
        assert _row(db_env.get_db, credits.Credit, user_id).credit == Decimal("7")
        assert _cards(db_env.get_db) == 1
        sub = _row(db_env.get_db, subscriptions.UserSubscription, user_id)
        assert sub.ends_at == _at("2029-06-30 06:00")


@pytest.mark.parametrize("count", [0, 4])
def test_admin_sets_current_cards_with_audit(db_env, client, count):
    api, _ = client
    _subscription(db_env.get_db, cards=2)
    response = api.post("/alice/reset-cards/set", json={"count": count})
    assert response.status_code == 200, response.text
    assert response.json()["reset_cards"] == count
    assert _cards(db_env.get_db) == count
    event = _events(db_env.get_db, "alice", "reset_cards_set")[0]
    assert event.old["reset_cards"] == 2
    assert event.new["reset_cards"] == count
    assert event.admin_id == "admin"


def test_set_cards_rejects_inactive_and_invalid_count(db_env, client):
    api, _ = client
    _subscription(db_env.get_db, ends_at=NOW - 1, cards=2)
    assert api.post("/alice/reset-cards/set", json={"count": 3}).status_code == 400
    assert api.post("/alice/reset-cards/set", json={"count": -1}).status_code == 422
    assert _cards(db_env.get_db) == 2
    assert not _events(db_env.get_db, "alice", "reset_cards_set")


def test_subscription_cards_survive_rollover_expiry_and_renewal(db_env, client):
    test_client, clock = client
    _subscription(db_env.get_db, cards=5, permanent=3, per_period=2,
                  granted_at=PERIOD_START - DAY, last_at=PERIOD_START - DAY)
    worker.reconcile_subscription_balance_once(NOW)
    assert subscriptions.ResetCards.get_balances("alice") == {
        "period_reset_cards": 2, "permanent_reset_cards": 3}
    response = test_client.post("/alice/expire")
    assert response.status_code == 200
    assert response.json()["reset_cards"] == response.json()["permanent_reset_cards"] == 3
    assert response.json()["period_reset_cards"] == 0
    assert response.json()["reset_cards_expires_at"] is None
    assert test_client.post("/me/reset-card/use").status_code == 400
    clock["now"] += 120
    response = test_client.post("/alice/extend", json={"days": 365, "operation_id": "annual-no-bonus"})
    assert response.status_code == 200
    # Annual duration has no implicit bonus.
    assert response.json()["permanent_reset_cards"] == 3
    assert response.json()["period_reset_cards"] == 2


def test_spending_prefers_period_then_subscription_cards_with_atomic_audit(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=1, permanent=2)
    first = test_client.post("/me/reset-card/use")
    assert first.status_code == 200
    assert (first.json()["period_reset_cards"], first.json()["permanent_reset_cards"]) == (0, 2)
    _set_cards(db_env.get_db, cards=0, credit="4")
    second = test_client.post("/me/reset-card/use")
    assert second.status_code == 200
    assert (second.json()["period_reset_cards"], second.json()["permanent_reset_cards"]) == (0, 1)
    events = _events(db_env.get_db, "alice", "reset_card_used")
    assert {e.new["card_type"] for e in events} == {"period", "permanent"}
    permanent_event = next(e for e in events if e.new["card_type"] == "permanent")
    assert permanent_event.new["expires_at"] is None


@pytest.mark.parametrize("mode", ["accumulate", "reset"])
def test_subscription_application_grants_once_and_preserves_subscription_cards(db_env, client, mode):
    test_client, _ = client
    _subscription(db_env.get_db, cards=4, permanent=5, per_period=1)
    before = _row(db_env.get_db, subscriptions.UserSubscription, "alice")
    payload = {"days": 365, "upgrade_mode": mode, "reset_cards_per_period": 2,
               "permanent_reset_cards": 2, "operation_id": f"apply-{mode}"}
    first = test_client.post("/alice/extend", json=payload)
    assert first.status_code == 200, first.text
    second = test_client.post("/alice/extend", json=payload)
    assert second.status_code == 200
    assert second.json()["subscription"]["ends_at"] == first.json()["subscription"]["ends_at"]
    assert second.json()["permanent_reset_cards"] == 7
    wallet = _row(db_env.get_db, credits.Credit, "alice")
    if mode == "accumulate":
        assert wallet.reset_cards == 4 and wallet.credit == Decimal("3")
        assert first.json()["subscription"]["balance_reset_anchor_at"] == before.balance_reset_anchor_at
    else:
        assert wallet.reset_cards == 2 and wallet.credit == Decimal("256")
    assert len(_events(db_env.get_db, "alice", "extended")) == 1
    changed = test_client.post("/alice/extend", json={**payload, "permanent_reset_cards": 3})
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "request_id_reused"


def test_policy_and_oneoff_without_duration_preserve_running_period(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=4, permanent=1, per_period=2)
    before = _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice"))
    result = test_client.post("/alice/extend", json={"reset_cards_per_period": 3,
        "permanent_reset_cards": 2, "operation_id": "policy-and-bonus", "upgrade_mode": "accumulate"})
    assert result.status_code == 200, result.text
    assert _cycle(_row(db_env.get_db, subscriptions.UserSubscription, "alice")) == before
    assert result.json()["permanent_reset_cards"] == 3
    assert result.json()["period_reset_cards"] == 4
    assert Decimal(result.json()["credit"]) == Decimal("3")


def test_adjustment_uses_exact_decimals_and_replays_without_double_adding(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, credit="0.100000000001", permanent=2)
    payload = {"credit_delta": "0.200000000002", "permanent_reset_cards_delta": 3,
               "expected_credit": "0.100000000001", "expected_permanent_reset_cards": 2,
               "request_id": "adjust-once"}
    first = test_client.post("/alice/adjustments", json=payload)
    assert first.status_code == 200, first.text
    assert Decimal(first.json()["status"]["credit"]) == Decimal("0.300000000003")
    second = test_client.post("/alice/adjustments", json=payload)
    assert second.status_code == 200 and second.json()["replayed"]
    assert second.json()["status"]["permanent_reset_cards"] == 5
    assert len(_logs(db_env.get_db)) == len(_events(db_env.get_db, "alice", "balance_adjusted")) == 1
    assert test_client.post("/alice/adjustments", json={**payload, "credit_delta": "1"}).status_code == 409


def test_stale_adjustment_and_insufficient_card_balance_change_nothing(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, credit="4", permanent=2)
    payload = {"credit_delta": "2", "permanent_reset_cards_delta": 1,
               "expected_credit": "3", "expected_permanent_reset_cards": 2, "request_id": "stale"}
    response = test_client.post("/alice/adjustments", json=payload)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "balance_changed"
    response = test_client.post("/alice/adjustments", json={**payload, "expected_credit": "4",
        "permanent_reset_cards_delta": -3, "request_id": "insufficient"})
    assert response.status_code == 400
    wallet = _row(db_env.get_db, credits.Credit, "alice")
    assert wallet.credit == Decimal("4") and wallet.permanent_reset_cards == 2
    assert _logs(db_env.get_db) == [] and _events(db_env.get_db, "alice") == []


def test_independent_card_adjustment_works_while_inactive(db_env, client):
    test_client, _ = client
    response = test_client.post("/dave/adjustments", json={"permanent_reset_cards_delta": 2,
        "expected_permanent_reset_cards": 0, "request_id": "inactive-subscription-cards"})
    assert response.status_code == 200, response.text
    assert response.json()["status"]["permanent_reset_cards"] == 2
    assert response.json()["status"]["reset_cards"] == 2
    response = test_client.post("/dave/adjustments", json={"period_reset_cards_delta": 2,
        "expected_period_reset_cards": 0, "request_id": "inactive-period-cards"})
    assert response.status_code == 400


def test_adjustment_rolls_back_wallet_log_event_and_receipt_on_error(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, credit="4", permanent=2)

    @sa.event.listens_for(db_env.engine, "before_cursor_execute")
    def fail_receipt(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO subscription_admin_operation"):
            raise RuntimeError("receipt failure")

    with pytest.raises(RuntimeError, match="receipt failure"):
        test_client.post("/alice/adjustments", json={"credit_delta": "2", "permanent_reset_cards_delta": 1,
            "expected_credit": "4", "expected_permanent_reset_cards": 2, "request_id": "rollback"})
    sa.event.remove(db_env.engine, "before_cursor_execute", fail_receipt)
    wallet = _row(db_env.get_db, credits.Credit, "alice")
    assert wallet.credit == Decimal("4") and wallet.permanent_reset_cards == 2
    assert _logs(db_env.get_db) == [] and _events(db_env.get_db, "alice") == []


def test_concurrent_adjustment_retries_apply_once(db_env):
    _subscription(db_env.get_db, credit="1", permanent=1)
    barrier = threading.Barrier(6)

    def apply(_):
        barrier.wait()
        return subscriptions.SubscriptionAdminOperations.adjust(user_id="alice", credit_delta=Decimal("2"),
            permanent_delta=2, period_delta=0, expected_credit=Decimal("1"), expected_permanent=1,
            expected_period=None, request_id="concurrent", fingerprint="same", admin_id="admin", now=NOW)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(apply, range(6)))
    assert sum(not r["replayed"] for r in results) == 1
    wallet = _row(db_env.get_db, credits.Credit, "alice")
    assert wallet.credit == Decimal("3") and wallet.permanent_reset_cards == 3
    assert len(_logs(db_env.get_db)) == 1


@pytest.mark.parametrize("payload", [
    {"credit_delta": "NaN", "expected_credit": "0"},
    {"credit_delta": "Infinity", "expected_credit": "0"},
    {"credit_delta": "1000001", "expected_credit": "0"},
    {"credit_delta": "1"}, {"permanent_reset_cards_delta": 1001, "expected_permanent_reset_cards": 0},
    {},
])
def test_adjustment_rejects_invalid_or_unpreviewed_values(client, payload):
    test_client, _ = client
    assert test_client.post("/alice/adjustments", json={**payload, "request_id": "invalid"}).status_code == 422


def test_first_use_claims_pending_period_cards_without_false_conflict(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=7, permanent=2, per_period=1,
                  granted_at=PERIOD_START - DAY, last_at=PERIOD_START)
    response = test_client.post("/me/reset-card/use")
    assert response.status_code == 200, response.text
    assert response.json()["period_reset_cards"] == 0
    assert response.json()["permanent_reset_cards"] == 2
    assert response.json()["subscription"]["reset_cards_granted_at"] == PERIOD_START


@pytest.mark.parametrize("mode", ["accumulate", "reset"])
def test_end_date_preview_and_apply_share_mode_and_card_policy(db_env, client, mode):
    test_client, _ = client
    _paid(db_env.get_db, per_period=1, cards=4)
    with db_env.get_db() as db:
        db.query(credits.Credit).filter_by(user_id="alice").update({"permanent_reset_cards": 2})
        db.commit()
    preview = test_client.post("/alice/end-date/preview", json={"ends_on": "2026-12-01",
        "upgrade_mode": mode}).json()
    response = test_client.post("/alice/extend", json={"ends_on": "2026-12-01",
        "upgrade_mode": mode, "reset_cards_per_period": 2, "permanent_reset_cards": 1,
        "operation_id": f"end-date-{mode}"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subscription"]["ends_at"] == preview["ends_at"]
    assert body["balance_reset"]["next_reset_at"] == preview["next_reset_at"]
    assert body["permanent_reset_cards"] == 3
    assert body["period_reset_cards"] == (2 if mode == "reset" else 4)
    assert Decimal(body["credit"]) == Decimal("256" if mode == "reset" else "7")
    assert preview["creates_period"] == (mode == "reset")


def test_subscription_application_rolls_back_every_change_if_receipt_fails(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, credit="4", cards=3, permanent=2)
    before = _row(db_env.get_db, subscriptions.UserSubscription, "alice").ends_at

    @sa.event.listens_for(db_env.engine, "before_cursor_execute")
    def fail_receipt(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO subscription_admin_operation"):
            raise RuntimeError("application receipt failure")

    with pytest.raises(RuntimeError, match="application receipt failure"):
        test_client.post("/alice/extend", json={"days": 365, "upgrade_mode": "reset",
            "permanent_reset_cards": 2, "reset_cards_per_period": 1, "operation_id": "apply-rollback"})
    sa.event.remove(db_env.engine, "before_cursor_execute", fail_receipt)
    wallet = _row(db_env.get_db, credits.Credit, "alice")
    assert (wallet.credit, wallet.reset_cards, wallet.permanent_reset_cards) == (Decimal("4"), 3, 2)
    assert _row(db_env.get_db, subscriptions.UserSubscription, "alice").ends_at == before
    assert _logs(db_env.get_db) == [] and _events(db_env.get_db, "alice") == []


def test_pending_subscription_cannot_use_or_receive_period_cards(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=2, permanent=3)
    with db_env.get_db() as db:
        db.query(subscriptions.UserSubscription).filter_by(user_id="alice").update({"starts_at": NOW + DAY})
        db.commit()
    body = test_client.get("/me").json()
    assert body["status"] == "pending" and not body["active"]
    assert body["period_reset_cards"] == 0 and body["permanent_reset_cards"] == 3
    assert test_client.post("/me/reset-card/use").status_code == 400
    result = test_client.post("/alice/adjustments", json={"period_reset_cards_delta": 1,
        "expected_period_reset_cards": 2, "request_id": "pending"})
    assert result.status_code == 400


def test_subscription_expiring_between_read_and_spend_does_not_consume_card(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=1, permanent=2)
    fired = []

    @sa.event.listens_for(db_env.engine, "before_cursor_execute")
    def expire_between_read_and_write(conn, cursor, statement, params, context, many):
        if statement.startswith("UPDATE credit SET") and not fired:
            fired.append(True)
            with db_env.engine.begin() as other:
                other.execute(sa.update(subscriptions.UserSubscription).values(ends_at=NOW))

    response = test_client.post("/me/reset-card/use")
    sa.event.remove(db_env.engine, "before_cursor_execute", expire_between_read_and_write)
    assert fired and response.status_code == 409
    wallet = _row(db_env.get_db, credits.Credit, "alice")
    assert (wallet.credit, wallet.reset_cards, wallet.permanent_reset_cards) == (Decimal("3"), 1, 2)
    assert _logs(db_env.get_db) == [] and _events(db_env.get_db, "alice") == []


def test_legacy_null_credit_is_adjusted_from_zero(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, permanent=2)
    with db_env.get_db() as db:
        db.query(credits.Credit).filter_by(user_id="alice").update({"credit": None})
        db.commit()
    response = test_client.post("/alice/adjustments", json={"credit_delta": "0.25",
        "expected_credit": "0", "request_id": "legacy-null"})
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["status"]["credit"]) == Decimal("0.25")
    assert response.json()["status"]["permanent_reset_cards"] == 2


def test_admin_conflicts_return_localized_explanations(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, credit="4", permanent=2)
    response = test_client.post("/alice/adjustments?lang=zh-CN", json={"credit_delta": "1",
        "expected_credit": "3", "request_id": "localized-stale"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "balance_changed"
    assert "重新确认" in response.json()["detail"]["message"]


def test_accumulating_time_preserves_custom_period_and_card_claim(db_env, client):
    test_client, _ = client
    _subscription(db_env.get_db, cards=4, permanent=2, per_period=1, interval=1, reset_credit="10")
    response = test_client.post("/alice/extend", json={"days": 30, "upgrade_mode": "accumulate",
        "operation_id": "preserve-custom-period"})
    assert response.status_code == 200, response.text
    sub = response.json()["subscription"]
    assert sub["balance_reset_interval_days"] == 1
    assert Decimal(sub["balance_reset_credit"]) == Decimal("10")
    assert sub["reset_cards_granted_at"] == PERIOD_START
    result = worker.reconcile_subscription_balance_once(NOW)
    assert result["card_grant_count"] == result["reset_count"] == 0
    assert subscriptions.ResetCards.get_balances("alice") == {
        "period_reset_cards": 4, "permanent_reset_cards": 2}


@pytest.mark.parametrize('field,before,delta', [
    ('credit', '0.300000000003', '-0.300000000003'),
    ('permanent_reset_cards', 2, -2),
    ('period_reset_cards', 4, -4),
])
def test_adjustment_can_set_a_balance_to_zero_without_touching_the_others(db_env, client, field, before, delta):
    test_client, _ = client
    _subscription(db_env.get_db, credit='0.300000000003', permanent=2, cards=4)
    payload = {f'{field}_delta': delta, f'expected_{field}': before, 'request_id': f'set-zero-{field}'}
    response = test_client.post('/alice/adjustments', json=payload)
    assert response.status_code == 200, response.text
    status = response.json()['status']
    expected = {'credit': Decimal('0.300000000003'), 'permanent_reset_cards': 2, 'period_reset_cards': 4}
    expected[field] = 0
    assert {key: Decimal(str(status[key])) for key in expected} == expected
    replay = test_client.post('/alice/adjustments', json=payload)
    assert replay.status_code == 200 and replay.json()['replayed']
    assert len(_events(db_env.get_db, 'alice', 'balance_adjusted')) == 1


@pytest.mark.parametrize("plan", ["trial", "subscription"])
def test_low_balance_notice_belongs_to_active_payer_once_per_period(db_env, plan):
    claim = subscriptions.SubscriptionEvents.claim_low_balance_notice
    _subscription(db_env.get_db, plan=plan, credit="1", reset_credit="10")
    assert not claim("bob", NOW)
    assert not claim("alice", NOW)  # Exactly ten percent.
    with db_env.get_db() as db:
        db.query(credits.Credit).filter_by(user_id="alice").update({"credit": Decimal("0.9999")})
        db.commit()
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(lambda _: claim("alice", NOW), range(4))) == 1
    assert not claim("alice", NOW + DAY)  # New boundary, previous balance still visible.
    with db_env.get_db() as db:
        db.query(subscriptions.UserSubscription).filter_by(user_id="alice").update(
            {"balance_reset_last_at": PERIOD_START + DAY})
        db.commit()
    assert claim("alice", NOW + DAY)
    assert not claim("alice", NOW + 20 * DAY)
    assert not claim("alice", ANCHOR - 2 * DAY)
    assert subscriptions.SubscriptionEvents.list_events_by_user_id("alice") == []
