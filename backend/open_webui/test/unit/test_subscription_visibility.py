from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from open_webui.models import subscriptions, users
from open_webui.models.groups import GroupMember
from open_webui.routers import subscriptions as routes
from open_webui.utils import subscription_balance_worker as worker


NOW = 1_789_545_600
DAY = 86400


@pytest.fixture
def subscription_data(monkeypatch):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for model in (users.User, GroupMember, subscriptions.UserSubscription, subscriptions.SubscriptionEvent):
        model.__table__.create(engine)

    with Session(engine) as db:
        for user_id, plan, days in (
            ("paid", "subscription", 5), ("long", "subscription", 30),
            ("trial", "trial", 10), ("expired", "subscription", 0),
            ("none", None, 0), ("deleted-paid", "subscription", 1),
            ("deleted-trial", "trial", 1), ("deleted-expired", "subscription", -1),
        ):
            db.add(users.User(
                id=user_id, name=user_id, email=f"{user_id}@example.test", role="user",
                created_at=NOW - DAY, updated_at=NOW, last_active_at=NOW,
            ))
            if plan is not None:
                db.add(subscriptions.UserSubscription(
                    id=f"sub-{user_id}", user_id=user_id, plan=plan,
                    starts_at=NOW - DAY, ends_at=NOW + days * DAY,
                    updated_at=NOW, created_at=NOW - DAY,
                ))
                db.add(subscriptions.SubscriptionEvent(
                    id=f"event-{user_id}", user_id=user_id, admin_id="deleted-admin",
                    action="created" if days > 0 else "expired", new={"plan": plan},
                    note="matching note", created_at=NOW - (1 if user_id.startswith("deleted-") else 10),
                ))
        for user_id in ("paid", "deleted-paid"):
            db.add(GroupMember(id=f"member-{user_id}", user_id=user_id, group_id="lab"))
        db.commit()
        db.query(users.User).filter(users.User.id.like("deleted-%")).delete(synchronize_session=False)
        db.commit()

        for module in (subscriptions, routes, worker):
            monkeypatch.setattr(module, "get_db", lambda: nullcontext(db))
        monkeypatch.setattr(users, "get_db_context", lambda *args, **kwargs: nullcontext(db))
        monkeypatch.setattr(routes, "_epoch_now", lambda: NOW)
        monkeypatch.setattr(users.time, "time", lambda: NOW)
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[routes.get_admin_user] = lambda: SimpleNamespace(id="admin", role="admin")
        with TestClient(app) as client:
            yield client, db
    engine.dispose()


def test_statuses_and_subscription_history_exclude_deleted_users(subscription_data):
    client, db = subscription_data
    queries = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def record_query(_connection, _cursor, statement, _parameters, _context, _many):
        queries.append(statement)

    response = client.post("/admin/statistics", json={"start_time": NOW - 100, "end_time": NOW})
    assert response.status_code == 200
    assert len(queries) == 3
    stats = response.json()
    assert stats["status_counts"] == {"active": 2, "trial": 1, "expired": 1, "pending": 0, "none": 1}
    assert stats["soon_expire_7d_count"] == 1
    assert stats["soon_expire_15d_count"] == 2
    assert stats["total_events"] == 4
    assert {row["name"]: row["value"] for row in stats["action_pie"]} == {"created": 3, "expired": 1}
    assert {row["name"]: row["value"] for row in stats["plan_pie"]} == {"subscription": 3, "trial": 1}
    assert {row["name"]: row["value"] for row in stats["active_plan_pie"]} == {"subscription": 2, "trial": 1}
    assert subscriptions.UserSubscriptions.get_subscription_by_user_id("deleted-paid") is None
    # History is retained; display eligibility depends on the subscriber, not the old administrator.
    assert db.query(subscriptions.UserSubscription).count() == 7
    assert db.query(subscriptions.SubscriptionEvent).count() == 7


@pytest.mark.parametrize("filters,expected", [({"group_id": "lab"}, 1), ({"query": "missing"}, 0)])
def test_filtered_statistics_share_the_existing_user_scope(subscription_data, filters, expected):
    client, _ = subscription_data
    response = client.post("/admin/statistics", json={"start_time": NOW - 100, "end_time": NOW, **filters})
    assert response.status_code == 200
    stats = response.json()
    assert stats["status_counts"] == {"active": expected, "trial": 0, "expired": 0, "pending": 0, "none": 0}
    assert stats["total_events"] == expected
    assert stats["soon_expire_7d_count"] == expected
    assert stats["soon_expire_15d_count"] == expected


def test_event_search_pagination_and_counts_do_not_restore_deleted_users(subscription_data):
    client, _ = subscription_data
    first = client.get("/admin/events", params={"limit": 2, "query": "matching"}).json()
    second = client.get("/admin/events", params={"limit": 2, "page": 2, "query": "matching"}).json()
    assert first["total"] == second["total"] == 4
    assert {row["user_id"] for row in first["results"] + second["results"]} == {"paid", "long", "trial", "expired"}

    store = subscriptions.SubscriptionEvents
    filters = {"user_ids": ["deleted-paid"], "note_query": "matching"}
    assert store.count_events(**filters) == 4
    assert len(store.list_events_by_page(**filters)) == 4
    assert store.list_events_by_user_id("deleted-paid") == []
    assert store.get_events_by_time(NOW - 100, NOW, user_ids=[]) == []
    assert store.count_events(user_ids=["deleted-paid"]) == 0


def test_user_subscription_filters_exclude_deleted_users(subscription_data):
    _, db = subscription_data
    for status, expected in (
        ("active", {"paid", "long", "trial"}), ("expired", {"expired"}), ("none", {"none"}),
    ):
        result = users.Users.get_users(filter={"subscription_status": status}, db=db)
        assert result["total"] == len(expected)
        assert {user.id for user in result["users"]} == expected


@pytest.mark.parametrize("delete_during_scan", [False, True])
def test_balance_worker_skips_deleted_subscribers(subscription_data, monkeypatch, delete_during_scan):
    _, db = subscription_data
    initialized = []
    changed = []

    def schedule(subscription, now):
        if delete_during_scan:
            db.query(users.User).filter(users.User.id.in_(["paid", "expired"])).delete(synchronize_session=False)
            db.commit()
        return {"period_start_at": now - 3600, "reset_credit": Decimal("10"), "mode": "reset_to"}

    monkeypatch.setattr(worker, "get_balance_reset_info", schedule)
    monkeypatch.setattr(worker, "Credits", SimpleNamespace(
        init_credit_by_user_id=lambda user_id: initialized.append(user_id) or SimpleNamespace(credit=Decimal("2")),
        get_credit_by_user_id=lambda user_id: SimpleNamespace(credit=Decimal("2")),
        set_credit_by_user_id=lambda form: changed.append((form.user_id, form.credit)),
    ))
    result = worker.reconcile_subscription_balance_once(NOW)
    assert result["reset_count"] == (2 if delete_during_scan else 3)
    assert result["expired_clear_count"] == (0 if delete_during_scan else 1)
    assert set(initialized) == ({"long", "trial"} if delete_during_scan else {"paid", "long", "trial"})
    assert set(changed) == (
        {("long", Decimal("10")), ("trial", Decimal("10"))}
        if delete_during_scan else
        {("paid", Decimal("10")), ("long", Decimal("10")), ("trial", Decimal("10")), ("expired", Decimal("0"))}
    )
    orphan = db.query(subscriptions.UserSubscription).filter_by(user_id="deleted-paid").one()
    assert orphan.balance_reset_last_at is None
    assert worker.reconcile_subscription_balance_once(NOW)["reset_count"] == 0
