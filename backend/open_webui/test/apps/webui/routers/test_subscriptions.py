"""
Subscription tests with fixed-time scenarios.

This file intentionally combines:
  1. Pure schedule/state-machine tests for the date math.
  2. Frozen-time router-function tests with lightweight fakes.

The goal is to validate the business rules without waiting for real time to
pass and without depending on an external database service.
"""

import asyncio
import importlib
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import ModuleType, SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from starlette.requests import Request

from open_webui.models.subscriptions import UserSubscriptionModel
from open_webui.utils.subscription_schedule import (
    _align_to_next_6am,
    _compute_interval_days_period,
    get_balance_reset_info,
    get_balance_reset_schedule,
    get_effective_reset_credit,
    DEFAULT_SUBSCRIPTION_RESET_CREDIT,
    DEFAULT_TRIAL_RESET_CREDIT,
    DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS,
    DEFAULT_TRIAL_DAYS,
    DEFAULT_TRIAL_RESET_INTERVAL_DAYS,
)

SECONDS_PER_DAY = 86400
TZ = "Asia/Shanghai"
TZINFO = ZoneInfo(TZ)


def _make_sub(
    plan="subscription",
    starts_at=None,
    ends_at=None,
    anchor_at=None,
    interval_days=None,
    reset_credit=None,
    last_at=None,
):
    now = int(time.time())
    return UserSubscriptionModel(
        id="test-sub-id",
        user_id="test-user-id",
        plan=plan,
        starts_at=starts_at or now,
        ends_at=ends_at or (now + 30 * SECONDS_PER_DAY),
        timezone=TZ,
        balance_reset_interval_days=interval_days,
        balance_reset_anchor_at=anchor_at,
        balance_reset_credit=reset_credit,
        balance_reset_last_at=last_at,
        balance_reset_mode="reset_to",
    )


def _compute_status_simple(sub, now):
    """Lightweight status check matching the router's _compute_status logic."""
    if not sub:
        return {"status": "none", "active": False, "expired": False}
    active = now < sub.ends_at
    return {
        "status": "active" if active else "expired",
        "active": active,
        "expired": not active,
    }


def _local_epoch(year, month, day, hour, minute=0, second=0):
    return int(
        datetime(year, month, day, hour, minute, second, tzinfo=TZINFO)
        .astimezone(timezone.utc)
        .timestamp()
    )


def _ceil_div(a, b):
    return -(-int(a) // int(b))


def _default_interval_for_plan(plan):
    return (
        DEFAULT_TRIAL_RESET_INTERVAL_DAYS
        if (plan or "").strip().lower() == "trial"
        else DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS
    )


def _default_credit_for_plan(plan):
    return (
        DEFAULT_TRIAL_RESET_CREDIT
        if (plan or "").strip().lower() == "trial"
        else DEFAULT_SUBSCRIPTION_RESET_CREDIT
    )


def _simulate_extend(now, existing=None, *, days, upgrade_mode="accumulate", plan=None):
    is_renewal = (not existing) or (existing.ends_at <= now)

    plan = (plan or (existing.plan if existing else "subscription")).strip() or "subscription"
    plan_l = plan.lower()

    existing_plan_l = ((existing.plan if existing else "") or "").strip().lower()
    plan_changed = bool(existing_plan_l and existing_plan_l != plan_l)

    base = _align_to_next_6am(now, TZ)

    remaining_days = 0
    if upgrade_mode == "accumulate" and existing and existing.ends_at > now:
        remaining_seconds = max(0, int(existing.ends_at) - int(base))
        remaining_days = _ceil_div(remaining_seconds, SECONDS_PER_DAY)

    total_days = days + remaining_days if upgrade_mode == "accumulate" else days
    ends_at = base + int(total_days) * SECONDS_PER_DAY

    force_last_at = None

    if is_renewal or upgrade_mode == "reset":
        starts_at = now
        anchor_at = _align_to_next_6am(now, TZ)
    elif existing and existing.ends_at > now and not plan_changed:
        starts_at = int(existing.starts_at)
        anchor_at = int(getattr(existing, "balance_reset_anchor_at", 0) or 0)
        if anchor_at <= 0:
            anchor_at = _align_to_next_6am(int(existing.starts_at), TZ)
    elif existing and existing.ends_at > now and plan_changed:
        starts_at = now
        if existing_plan_l == "trial":
            remaining_trial_seconds = max(0, int(existing.ends_at) - now)
            remaining_trial_days_for_anchor = _ceil_div(
                remaining_trial_seconds, SECONDS_PER_DAY
            )
            anchor_at = (
                _align_to_next_6am(now, TZ)
                + remaining_trial_days_for_anchor * SECONDS_PER_DAY
            )
            force_last_at = anchor_at
        else:
            anchor_at = _align_to_next_6am(now, TZ)
    else:
        starts_at = now
        anchor_at = _align_to_next_6am(now, TZ)

    should_grant_balance = is_renewal or plan_changed or upgrade_mode == "reset"

    if force_last_at is not None:
        last_at = force_last_at
    elif should_grant_balance:
        last_at = None
    else:
        last_at = getattr(existing, "balance_reset_last_at", None) if existing else None

    sub = UserSubscriptionModel(
        id="simulated-sub-id",
        user_id="simulated-user-id",
        plan=plan,
        starts_at=starts_at,
        ends_at=ends_at,
        timezone=TZ,
        balance_reset_interval_days=_default_interval_for_plan(plan),
        balance_reset_anchor_at=anchor_at,
        balance_reset_credit=_default_credit_for_plan(plan),
        balance_reset_last_at=last_at,
        balance_reset_mode="reset_to",
    )

    if should_grant_balance:
        info0 = get_balance_reset_info(sub, now)
        if info0:
            sub.balance_reset_last_at = int(info0["period_start_at"])

    return sub, get_balance_reset_info(sub, now)


def _make_request(
    *,
    path="/api/v1/subscriptions/test-user/extend",
    method="POST",
    lang="zh-CN",
) -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": f"lang={lang}".encode(),
            "headers": [(b"accept-language", lang.encode())],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }
    )


def _make_demo_active_subscription():
    anchor = _local_epoch(2026, 3, 3, 6, 0)
    return _make_sub(
        plan="subscription",
        starts_at=_local_epoch(2026, 3, 3, 5, 0),
        ends_at=_local_epoch(2026, 4, 2, 6, 0),
        anchor_at=anchor,
        interval_days=30,
        reset_credit=DEFAULT_SUBSCRIPTION_RESET_CREDIT,
        last_at=anchor,
    )


def _make_demo_trial_subscription(start_at=None):
    start_at = start_at or _local_epoch(2026, 3, 18, 5, 0)
    anchor = _align_to_next_6am(start_at, TZ)
    return _make_sub(
        plan="trial",
        starts_at=start_at,
        ends_at=anchor + DEFAULT_TRIAL_RESET_INTERVAL_DAYS * DEFAULT_TRIAL_DAYS * SECONDS_PER_DAY,
        anchor_at=anchor,
        interval_days=DEFAULT_TRIAL_RESET_INTERVAL_DAYS,
        reset_credit=DEFAULT_TRIAL_RESET_CREDIT,
        last_at=anchor,
    )


class _FakeUsers:
    def __init__(self, user_id="test-user"):
        self.user_id = user_id

    def get_user_by_id(self, user_id):
        if user_id != self.user_id:
            return None
        return SimpleNamespace(id=user_id, name="Test User")


class _FakeSubscriptionStore:
    def __init__(self, now, current=None):
        self.now = now
        self.current = current
        self.upsert_calls = []
        self.expire_calls = []
        self.updated_balance_reset_last_at = None
        self.marked_credit_cleared_at = None

    def get_subscription_by_user_id(self, user_id):
        return self.current

    def upsert_subscription(
        self,
        *,
        user_id,
        plan,
        starts_at,
        ends_at,
        timezone="Asia/Shanghai",
        balance_reset_interval_days=None,
        balance_reset_anchor_at=None,
        balance_reset_credit=None,
        balance_reset_last_at=None,
        balance_reset_time_of_day=None,
        balance_reset_mode="reset_to",
        note=None,
    ):
        created_at = getattr(self.current, "created_at", self.now)
        sub_id = getattr(self.current, "id", "fake-sub-id")
        sub = UserSubscriptionModel(
            id=sub_id,
            user_id=user_id,
            plan=plan,
            starts_at=starts_at,
            ends_at=ends_at,
            timezone=timezone,
            balance_reset_interval_days=balance_reset_interval_days,
            balance_reset_anchor_at=balance_reset_anchor_at,
            balance_reset_credit=balance_reset_credit,
            balance_reset_last_at=balance_reset_last_at,
            balance_reset_time_of_day=balance_reset_time_of_day,
            balance_reset_mode=balance_reset_mode,
            note=note,
            created_at=created_at,
            updated_at=self.now,
        )
        self.current = sub
        self.upsert_calls.append(sub)
        return sub

    def expire_subscription(self, *, user_id, ends_at=None):
        if self.current is None:
            return None
        self.current.ends_at = ends_at if ends_at is not None else self.now
        self.current.updated_at = self.now
        self.expire_calls.append((user_id, self.current.ends_at))
        return self.current

    def update_balance_reset_last_at(self, *, user_id, at):
        self.updated_balance_reset_last_at = at
        if self.current is not None:
            self.current.balance_reset_last_at = at

    def mark_credit_cleared(self, *, user_id, at=None):
        self.marked_credit_cleared_at = at if at is not None else self.now
        if self.current is not None:
            self.current.credit_cleared_at = self.marked_credit_cleared_at


class _FakeCredits:
    def __init__(self):
        self.current = SimpleNamespace(credit=Decimal("0"))
        self.init_calls = []
        self.set_calls = []

    def init_credit_by_user_id(self, *, user_id):
        self.init_calls.append(user_id)
        return self.current

    def set_credit_by_user_id(self, form):
        self.set_calls.append(form)
        self.current.credit = Decimal(form.credit)
        return self.current


class _FakeSubscriptionEvents:
    def __init__(self):
        self.calls = []

    def create_event(self, **kwargs):
        self.calls.append(kwargs)
        return kwargs


def _setup_subscription_route_world(monkeypatch, now, existing=None, user_id="test-user"):
    fake_auth = ModuleType("open_webui.utils.auth")
    fake_auth.get_admin_user = lambda: SimpleNamespace(id="fake-admin")
    fake_auth.get_verified_user = lambda: SimpleNamespace(id=user_id)

    monkeypatch.setitem(sys.modules, "open_webui.utils.auth", fake_auth)
    monkeypatch.delitem(sys.modules, "open_webui.routers.subscriptions", raising=False)
    monkeypatch.delitem(sys.modules, "open_webui.config", raising=False)
    monkeypatch.delitem(sys.modules, "open_webui.utils.access_control", raising=False)

    subscription_routes = importlib.import_module("open_webui.routers.subscriptions")

    store = _FakeSubscriptionStore(now=now, current=existing)
    credits = _FakeCredits()
    events = _FakeSubscriptionEvents()
    users = _FakeUsers(user_id=user_id)

    monkeypatch.setattr(subscription_routes, "_epoch_now", lambda: now)
    monkeypatch.setattr(subscription_routes, "UserSubscriptions", store)
    monkeypatch.setattr(subscription_routes, "Credits", credits)
    monkeypatch.setattr(subscription_routes, "SubscriptionEvents", events)
    monkeypatch.setattr(subscription_routes, "Users", users)

    return subscription_routes, store, credits, events


# ---------------------------------------------------------------------------
# _compute_interval_days_period
# ---------------------------------------------------------------------------


class TestComputeIntervalDaysPeriod:
    def test_now_before_anchor(self):
        anchor = 1_000_000
        now = anchor - 100
        start, end = _compute_interval_days_period(anchor, now, 30)
        assert start == anchor
        assert end == anchor + 30 * SECONDS_PER_DAY

    def test_now_at_anchor(self):
        anchor = 1_000_000
        start, end = _compute_interval_days_period(anchor, anchor, 30)
        assert start == anchor
        assert end == anchor + 30 * SECONDS_PER_DAY

    def test_mid_first_period(self):
        anchor = 1_000_000
        now = anchor + 15 * SECONDS_PER_DAY
        start, end = _compute_interval_days_period(anchor, now, 30)
        assert start == anchor
        assert end == anchor + 30 * SECONDS_PER_DAY

    def test_mid_second_period(self):
        anchor = 1_000_000
        now = anchor + 45 * SECONDS_PER_DAY
        start, end = _compute_interval_days_period(anchor, now, 30)
        assert start == anchor + 30 * SECONDS_PER_DAY
        assert end == anchor + 60 * SECONDS_PER_DAY

    def test_daily_interval(self):
        anchor = 1_000_000
        now = anchor + 2 * SECONDS_PER_DAY + 100
        start, end = _compute_interval_days_period(anchor, now, 1)
        assert start == anchor + 2 * SECONDS_PER_DAY
        assert end == anchor + 3 * SECONDS_PER_DAY

    def test_future_anchor_returns_anchor_as_start(self):
        """When anchor is in the future, period_start = anchor."""
        anchor = 1_000_000
        now = anchor - 5 * SECONDS_PER_DAY
        start, end = _compute_interval_days_period(anchor, now, 30)
        assert start == anchor
        assert start > now


# ---------------------------------------------------------------------------
# get_effective_reset_credit
# ---------------------------------------------------------------------------


class TestEffectiveResetCredit:
    def test_trial_default(self):
        sub = _make_sub(plan="trial")
        assert get_effective_reset_credit(sub) == DEFAULT_TRIAL_RESET_CREDIT

    def test_subscription_default(self):
        sub = _make_sub(plan="subscription")
        assert get_effective_reset_credit(sub) == DEFAULT_SUBSCRIPTION_RESET_CREDIT

    def test_explicit_override(self):
        sub = _make_sub(plan="subscription", reset_credit=Decimal("200"))
        assert get_effective_reset_credit(sub) == Decimal("200")


# ---------------------------------------------------------------------------
# Business Scenarios
# ---------------------------------------------------------------------------


class TestScenario1_ActiveAccumulate30SamePlan:
    """Active sub + accumulate +30: only extend ends_at, no balance re-grant."""

    def test_balance_info_unchanged(self):
        now = int(time.time())
        anchor = _align_to_next_6am(now - 15 * SECONDS_PER_DAY, TZ)
        # After accumulate +30: ends_at extended from +15d to +45d
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 15 * SECONDS_PER_DAY,
            ends_at=now + 45 * SECONDS_PER_DAY,
            anchor_at=anchor,
            interval_days=30,
            last_at=anchor,
        )
        info = get_balance_reset_info(sub, now)
        assert info is not None
        assert info["interval_days"] == 30
        # period_start should be anchor (still in first period)
        assert info["period_start_at"] == anchor
        # next_reset is anchor + 30 days, and it's before ends_at
        assert info["next_reset_at"] == anchor + 30 * SECONDS_PER_DAY

    def test_next_reset_unchanged_after_extend(self):
        """Extending ends_at doesn't change current period or next_reset."""
        now = int(time.time())
        anchor = _align_to_next_6am(now - 15 * SECONDS_PER_DAY, TZ)
        sub_before = _make_sub(
            plan="subscription",
            starts_at=now - 15 * SECONDS_PER_DAY,
            ends_at=now + 45 * SECONDS_PER_DAY,
            anchor_at=anchor, interval_days=30, last_at=anchor,
        )
        sub_after = _make_sub(
            plan="subscription",
            starts_at=now - 15 * SECONDS_PER_DAY,
            ends_at=now + 75 * SECONDS_PER_DAY,  # extended further
            anchor_at=anchor, interval_days=30, last_at=anchor,
        )
        info_before = get_balance_reset_info(sub_before, now)
        info_after = get_balance_reset_info(sub_after, now)
        # next_reset_at should be the same regardless of ends_at extension
        assert info_before["next_reset_at"] == info_after["next_reset_at"]


class TestScenario2_ActiveAccumulate90SamePlan:
    """Active sub + accumulate +90: same as scenario 1, just longer."""

    def test_multiple_future_resets(self):
        now = int(time.time())
        anchor = _align_to_next_6am(now - 5 * SECONDS_PER_DAY, TZ)
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 5 * SECONDS_PER_DAY,
            ends_at=now + 115 * SECONDS_PER_DAY,  # +90 accumulated
            anchor_at=anchor, interval_days=30, last_at=anchor,
        )
        info = get_balance_reset_info(sub, now)
        assert info is not None
        # Still in first period
        assert info["next_reset_at"] == anchor + 30 * SECONDS_PER_DAY
        # next_reset is before ends_at
        assert info["next_reset_at"] < sub.ends_at


class TestScenario3_ActiveAccumulate45Custom:
    """Active sub + accumulate +45: total 75 days, resets at 30, 60, expires at 75."""

    def test_reset_schedule_75_days(self):
        now = int(time.time())
        anchor = _align_to_next_6am(now - 15 * SECONDS_PER_DAY, TZ)
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 15 * SECONDS_PER_DAY,
            ends_at=anchor + 75 * SECONDS_PER_DAY,
            anchor_at=anchor, interval_days=30, last_at=anchor,
        )
        info = get_balance_reset_info(sub, now)
        # First reset at anchor + 30
        assert info["next_reset_at"] == anchor + 30 * SECONDS_PER_DAY

        # At day 31: second period, next_reset at anchor + 60
        info2 = get_balance_reset_info(sub, anchor + 31 * SECONDS_PER_DAY)
        assert info2["next_reset_at"] == anchor + 60 * SECONDS_PER_DAY

        # At day 61: third period, next_reset would be anchor + 90 > ends_at → None
        info3 = get_balance_reset_info(sub, anchor + 61 * SECONDS_PER_DAY)
        assert info3["next_reset_at"] is None


class TestScenario4_ExpiredResubscribe:
    """Expired → resubscribe +30: new cycle."""

    def test_expired_status(self):
        now = int(time.time())
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 45 * SECONDS_PER_DAY,
            ends_at=now - 15 * SECONDS_PER_DAY,
        )
        status = _compute_status_simple(sub, now)
        assert status["expired"] is True
        assert status["active"] is False

    def test_resubscribed_is_active(self):
        now = int(time.time())
        anchor = _align_to_next_6am(now, TZ)
        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=anchor + 30 * SECONDS_PER_DAY,
            anchor_at=anchor, interval_days=30,
        )
        status = _compute_status_simple(sub, now)
        assert status["active"] is True

        info = get_balance_reset_info(sub, now)
        assert info is not None
        assert info["reset_credit"] == DEFAULT_SUBSCRIPTION_RESET_CREDIT


class TestScenario5_TrialReset30:
    """Trial + reset +30: immediate switch to subscription."""

    def test_after_reset(self):
        now = int(time.time())
        anchor = _align_to_next_6am(now, TZ)
        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=anchor + 30 * SECONDS_PER_DAY,
            anchor_at=anchor, interval_days=30,
            reset_credit=DEFAULT_SUBSCRIPTION_RESET_CREDIT,
        )
        status = _compute_status_simple(sub, now)
        assert status["active"] is True

        info = get_balance_reset_info(sub, now)
        assert info["reset_credit"] == DEFAULT_SUBSCRIPTION_RESET_CREDIT
        assert info["interval_days"] == 30


class TestScenario6_TrialAccumulate45:
    """Trial + accumulate +45 with plan change.

    Remaining trial days extend the first 30-day period:
    anchor = next_6am(now) + remaining_trial_days * 86400
    First reset at anchor + 30 = remaining_trial + 30 from now.
    """

    def test_future_anchor_correct_first_reset(self):
        now = int(time.time())
        remaining_trial_days = 2
        base = _align_to_next_6am(now, TZ)
        future_anchor = base + remaining_trial_days * SECONDS_PER_DAY

        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=base + (remaining_trial_days + 45) * SECONDS_PER_DAY,
            anchor_at=future_anchor,
            interval_days=30,
            last_at=future_anchor,
        )
        info = get_balance_reset_info(sub, now)
        assert info is not None
        # period_start should be future_anchor (since now < anchor)
        assert info["period_start_at"] == future_anchor
        # next_reset = anchor + 30 days
        assert info["next_reset_at"] == future_anchor + 30 * SECONDS_PER_DAY

    def test_last_reset_at_capped_at_now(self):
        """Display: last_reset_at should not show future time."""
        now = int(time.time())
        remaining_trial_days = 2
        base = _align_to_next_6am(now, TZ)
        future_anchor = base + remaining_trial_days * SECONDS_PER_DAY

        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=base + (remaining_trial_days + 45) * SECONDS_PER_DAY,
            anchor_at=future_anchor, interval_days=30,
            last_at=future_anchor,
        )
        info = get_balance_reset_info(sub, now)
        assert info["last_reset_at"] <= now

    def test_worker_wont_trigger_before_anchor(self):
        """Worker should not reset balance before the anchor period starts."""
        now = int(time.time())
        remaining_trial_days = 2
        base = _align_to_next_6am(now, TZ)
        future_anchor = base + remaining_trial_days * SECONDS_PER_DAY

        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=base + (remaining_trial_days + 45) * SECONDS_PER_DAY,
            anchor_at=future_anchor, interval_days=30,
            last_at=future_anchor,
        )
        info = get_balance_reset_info(sub, now)
        # Worker guard: period_start_at > now → skip
        assert info["period_start_at"] > now

    def test_worker_triggers_after_anchor(self):
        """After the anchor time arrives, the next period reset should work."""
        now = int(time.time())
        remaining_trial_days = 2
        base = _align_to_next_6am(now, TZ)
        future_anchor = base + remaining_trial_days * SECONDS_PER_DAY

        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=base + (remaining_trial_days + 45) * SECONDS_PER_DAY,
            anchor_at=future_anchor, interval_days=30,
            last_at=future_anchor,
        )
        # Simulate time at anchor + 30 days + 1 second
        future_now = future_anchor + 30 * SECONDS_PER_DAY + 1
        info = get_balance_reset_info(sub, future_now)
        # period_start should be anchor + 30
        assert info["period_start_at"] == future_anchor + 30 * SECONDS_PER_DAY
        # Worker: period_start_at <= future_now → should trigger
        assert info["period_start_at"] <= future_now


class TestScenario7_ExpiryClears:
    """Subscription expiry: status should be expired."""

    def test_expired(self):
        now = int(time.time())
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 31 * SECONDS_PER_DAY,
            ends_at=now - 1,
        )
        status = _compute_status_simple(sub, now)
        assert status["expired"] is True
        assert status["active"] is False


class TestScenario8_NoSubscriptionAdminBalance:
    """No subscription but admin-granted balance: status is 'none'."""

    def test_none_status(self):
        status = _compute_status_simple(None, int(time.time()))
        assert status["status"] == "none"
        assert status["active"] is False
        assert status["expired"] is False


class TestScenario9_ExpiredBlocked:
    """Expired subscription: ends_at <= now, should be blocked."""

    def test_blocked(self):
        now = int(time.time())
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 31 * SECONDS_PER_DAY,
            ends_at=now - 1,
        )
        assert sub.ends_at <= now
        status = _compute_status_simple(sub, now)
        assert status["expired"] is True


# ---------------------------------------------------------------------------
# Worker guard: future period_start_at
# ---------------------------------------------------------------------------


class TestWorkerFutureAnchorGuard:
    def test_future_period_start_skipped(self):
        now = int(time.time())
        future_anchor = now + 5 * SECONDS_PER_DAY
        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=now + 60 * SECONDS_PER_DAY,
            anchor_at=future_anchor, interval_days=30,
        )
        info = get_balance_reset_info(sub, now)
        assert info is not None
        assert info["period_start_at"] == future_anchor
        assert info["period_start_at"] > now


# ---------------------------------------------------------------------------
# Display: last_reset_at cap
# ---------------------------------------------------------------------------


class TestDisplayLastResetCap:
    def test_future_last_reset_capped(self):
        now = int(time.time())
        future_last = now + 3 * SECONDS_PER_DAY
        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=now + 60 * SECONDS_PER_DAY,
            anchor_at=now + 3 * SECONDS_PER_DAY,
            last_at=future_last,
        )
        info = get_balance_reset_info(sub, now)
        assert info["last_reset_at"] <= now

    def test_past_last_reset_unchanged(self):
        now = int(time.time())
        past_last = now - 5 * SECONDS_PER_DAY
        anchor = _align_to_next_6am(now - 10 * SECONDS_PER_DAY, TZ)
        sub = _make_sub(
            plan="subscription",
            starts_at=now - 10 * SECONDS_PER_DAY,
            ends_at=now + 50 * SECONDS_PER_DAY,
            anchor_at=anchor, interval_days=30,
            last_at=past_last,
        )
        info = get_balance_reset_info(sub, now)
        assert info["last_reset_at"] == past_last

    def test_none_last_reset_stays_none(self):
        now = int(time.time())
        anchor = _align_to_next_6am(now, TZ)
        sub = _make_sub(
            plan="subscription",
            starts_at=now,
            ends_at=now + 30 * SECONDS_PER_DAY,
            anchor_at=anchor, interval_days=30,
            last_at=None,
        )
        info = get_balance_reset_info(sub, now)
        assert info["last_reset_at"] is None


# ---------------------------------------------------------------------------
# Pure trial behavior
# ---------------------------------------------------------------------------


class TestPureTrialSchedule:
    def test_trial_without_subscription_changes_is_daily_8_for_3_days(self):
        sub = UserSubscriptionModel(
            id="trial-only",
            user_id="trial-user",
            plan="trial",
            starts_at=_local_epoch(2026, 3, 18, 5, 0),
            ends_at=_local_epoch(2026, 3, 21, 6, 0),
            timezone=TZ,
            balance_reset_interval_days=1,
            balance_reset_anchor_at=_local_epoch(2026, 3, 18, 6, 0),
            balance_reset_credit=DEFAULT_TRIAL_RESET_CREDIT,
            balance_reset_last_at=None,
            balance_reset_mode="reset_to",
        )

        info_start = get_balance_reset_info(sub, _local_epoch(2026, 3, 18, 5, 0))
        info_day2 = get_balance_reset_info(sub, _local_epoch(2026, 3, 19, 6, 1))

        assert info_start["reset_credit"] == DEFAULT_TRIAL_RESET_CREDIT
        assert info_start["interval_days"] == 1
        assert info_start["period_start_at"] == _local_epoch(2026, 3, 18, 6, 0)
        assert info_start["next_reset_at"] == _local_epoch(2026, 3, 19, 6, 0)

        assert info_day2["period_start_at"] == _local_epoch(2026, 3, 19, 6, 0)
        assert info_day2["next_reset_at"] == _local_epoch(2026, 3, 20, 6, 0)

    def test_trial_last_day_has_no_extra_reset_at_expiry(self):
        sub = UserSubscriptionModel(
            id="trial-only",
            user_id="trial-user",
            plan="trial",
            starts_at=_local_epoch(2026, 3, 18, 5, 0),
            ends_at=_local_epoch(2026, 3, 21, 6, 0),
            timezone=TZ,
            balance_reset_interval_days=1,
            balance_reset_anchor_at=_local_epoch(2026, 3, 18, 6, 0),
            balance_reset_credit=DEFAULT_TRIAL_RESET_CREDIT,
            balance_reset_last_at=None,
            balance_reset_mode="reset_to",
        )

        info_last_day = get_balance_reset_info(sub, _local_epoch(2026, 3, 20, 6, 1))

        assert info_last_day["reset_credit"] == DEFAULT_TRIAL_RESET_CREDIT
        assert info_last_day["period_start_at"] == _local_epoch(2026, 3, 20, 6, 0)
        assert info_last_day["next_reset_at"] is None


# ---------------------------------------------------------------------------
# Edge cases for 050 demo scenarios
# ---------------------------------------------------------------------------


class TestDemoBoundaryScenarios:
    def test_no_subscription_accumulate_equals_reset_before_6am(self):
        now = _local_epoch(2026, 3, 18, 5, 59)

        sub_acc, info_acc = _simulate_extend(
            now, None, days=45, upgrade_mode="accumulate", plan="subscription"
        )
        sub_reset, info_reset = _simulate_extend(
            now, None, days=45, upgrade_mode="reset", plan="subscription"
        )

        assert sub_acc.ends_at == sub_reset.ends_at == _local_epoch(2026, 5, 2, 6, 0)
        assert (
            sub_acc.balance_reset_anchor_at
            == sub_reset.balance_reset_anchor_at
            == _local_epoch(2026, 3, 18, 6, 0)
        )
        assert info_acc["next_reset_at"] == info_reset["next_reset_at"] == _local_epoch(
            2026, 4, 17, 6, 0
        )

    def test_expired_subscription_accumulate_equals_reset(self):
        existing_anchor = _local_epoch(2026, 3, 3, 6, 0)
        existing = _make_sub(
            plan="subscription",
            starts_at=_local_epoch(2026, 3, 3, 5, 59),
            ends_at=_local_epoch(2026, 4, 2, 6, 0),
            anchor_at=existing_anchor,
            last_at=existing_anchor,
        )
        now = _local_epoch(2026, 4, 2, 6, 1)

        sub_acc, info_acc = _simulate_extend(
            now, existing, days=75, upgrade_mode="accumulate", plan="subscription"
        )
        sub_reset, info_reset = _simulate_extend(
            now, existing, days=75, upgrade_mode="reset", plan="subscription"
        )

        assert sub_acc.ends_at == sub_reset.ends_at == _local_epoch(2026, 6, 17, 6, 0)
        assert (
            sub_acc.balance_reset_anchor_at
            == sub_reset.balance_reset_anchor_at
            == _local_epoch(2026, 4, 3, 6, 0)
        )
        assert info_acc["next_reset_at"] == info_reset["next_reset_at"] == _local_epoch(
            2026, 5, 3, 6, 0
        )

    def test_trial_same_day_accumulate_30_has_no_next_reset(self):
        existing = _make_sub(
            plan="trial",
            starts_at=_local_epoch(2026, 3, 18, 5, 0),
            ends_at=_local_epoch(2026, 3, 21, 6, 0),
            anchor_at=_local_epoch(2026, 3, 18, 6, 0),
            last_at=_local_epoch(2026, 3, 18, 6, 0),
        )
        now = _local_epoch(2026, 3, 18, 5, 59)

        sub, info = _simulate_extend(
            now, existing, days=30, upgrade_mode="accumulate", plan="subscription"
        )

        assert sub.ends_at == _local_epoch(2026, 4, 20, 6, 0)
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 22, 6, 0)
        assert info["next_reset_at"] is None

    def test_trial_day_one_reset_changes_across_6am_boundary(self):
        existing = _make_sub(
            plan="trial",
            starts_at=_local_epoch(2026, 3, 18, 5, 0),
            ends_at=_local_epoch(2026, 3, 21, 6, 0),
            anchor_at=_local_epoch(2026, 3, 18, 6, 0),
            last_at=_local_epoch(2026, 3, 18, 6, 0),
        )

        before_now = _local_epoch(2026, 3, 19, 5, 59)
        after_now = _local_epoch(2026, 3, 19, 6, 1)

        sub_before, info_before = _simulate_extend(
            before_now, existing, days=31, upgrade_mode="reset", plan="subscription"
        )
        sub_after, info_after = _simulate_extend(
            after_now, existing, days=31, upgrade_mode="reset", plan="subscription"
        )

        assert sub_before.ends_at == _local_epoch(2026, 4, 19, 6, 0)
        assert sub_before.balance_reset_anchor_at == _local_epoch(2026, 3, 19, 6, 0)
        assert info_before["next_reset_at"] == _local_epoch(2026, 4, 18, 6, 0)

        assert sub_after.ends_at == _local_epoch(2026, 4, 20, 6, 0)
        assert sub_after.balance_reset_anchor_at == _local_epoch(2026, 3, 20, 6, 0)
        assert info_after["next_reset_at"] == _local_epoch(2026, 4, 19, 6, 0)

    def test_active_subscription_accumulate_30_is_stable_across_6am_boundary(self):
        anchor = _local_epoch(2026, 3, 3, 6, 0)
        existing = _make_sub(
            plan="subscription",
            starts_at=_local_epoch(2026, 3, 3, 5, 59),
            ends_at=_local_epoch(2026, 4, 2, 6, 0),
            anchor_at=anchor,
            last_at=anchor,
        )

        before_now = _local_epoch(2026, 3, 18, 5, 59)
        after_now = _local_epoch(2026, 3, 18, 6, 1)

        sub_before, info_before = _simulate_extend(
            before_now, existing, days=30, upgrade_mode="accumulate", plan="subscription"
        )
        sub_after, info_after = _simulate_extend(
            after_now, existing, days=30, upgrade_mode="accumulate", plan="subscription"
        )

        assert sub_before.ends_at == sub_after.ends_at == _local_epoch(2026, 5, 2, 6, 0)
        assert sub_before.balance_reset_anchor_at == sub_after.balance_reset_anchor_at == anchor
        assert info_before["next_reset_at"] == info_after["next_reset_at"] == _local_epoch(
            2026, 4, 2, 6, 0
        )


class TestExpandedScenarioMatrix:
    @pytest.mark.parametrize(
        ("days", "upgrade_mode", "expected_end", "expected_next_reset"),
        [
            (
                45,
                "accumulate",
                _local_epoch(2026, 5, 2, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                95,
                "accumulate",
                _local_epoch(2026, 6, 21, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                45,
                "reset",
                _local_epoch(2026, 5, 2, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                87,
                "reset",
                _local_epoch(2026, 6, 13, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                60,
                "reset",
                _local_epoch(2026, 5, 17, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                30,
                "accumulate",
                _local_epoch(2026, 4, 17, 6, 0),
                None,
            ),
        ],
    )
    def test_no_subscription_variants(self, days, upgrade_mode, expected_end, expected_next_reset):
        now = _local_epoch(2026, 3, 18, 5, 59)
        sub, info = _simulate_extend(
            now,
            None,
            days=days,
            upgrade_mode=upgrade_mode,
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.ends_at == expected_end
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 18, 6, 0)
        assert info["next_reset_at"] == expected_next_reset
        assert info["reset_credit"] == DEFAULT_SUBSCRIPTION_RESET_CREDIT

    def test_no_subscription_after_6am_aligns_to_next_day_6am(self):
        now = _local_epoch(2026, 3, 18, 8, 30)
        sub, info = _simulate_extend(
            now,
            None,
            days=60,
            upgrade_mode="reset",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 19, 6, 0)
        assert sub.ends_at == _local_epoch(2026, 5, 18, 6, 0)
        assert info["next_reset_at"] == _local_epoch(2026, 4, 18, 6, 0)

    @pytest.mark.parametrize(
        ("days", "expected_end"),
        [
            (30, _local_epoch(2026, 5, 2, 6, 0)),
            (45, _local_epoch(2026, 5, 17, 6, 0)),
            (90, _local_epoch(2026, 7, 1, 6, 0)),
        ],
    )
    def test_active_subscription_accumulate_variants_preserve_cycle(self, days, expected_end):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_active_subscription()

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode="accumulate",
            plan="subscription",
        )

        assert sub.starts_at == existing.starts_at
        assert sub.ends_at == expected_end
        assert sub.balance_reset_anchor_at == existing.balance_reset_anchor_at
        assert sub.balance_reset_last_at == existing.balance_reset_last_at
        assert info["next_reset_at"] == _local_epoch(2026, 4, 2, 6, 0)
        assert info["last_reset_at"] == existing.balance_reset_last_at

    @pytest.mark.parametrize(
        ("days", "expected_end"),
        [
            (75, _local_epoch(2026, 6, 1, 6, 0)),
            (360, _local_epoch(2027, 3, 13, 6, 0)),
        ],
    )
    def test_active_subscription_reset_variants_restart_cycle(self, days, expected_end):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_active_subscription()

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode="reset",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.ends_at == expected_end
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 18, 6, 0)
        assert sub.balance_reset_last_at == _local_epoch(2026, 3, 18, 6, 0)
        assert info["next_reset_at"] == _local_epoch(2026, 4, 17, 6, 0)
        assert info["last_reset_at"] <= now

    @pytest.mark.parametrize(
        ("days", "expected_end", "expected_next_reset"),
        [
            (30, _local_epoch(2026, 4, 20, 6, 0), None),
            (65, _local_epoch(2026, 5, 25, 6, 0), _local_epoch(2026, 4, 21, 6, 0)),
        ],
    )
    def test_trial_same_day_accumulate_variants(self, days, expected_end, expected_next_reset):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode="accumulate",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.ends_at == expected_end
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 22, 6, 0)
        assert sub.balance_reset_last_at == _local_epoch(2026, 3, 22, 6, 0)
        assert info["next_reset_at"] == expected_next_reset
        assert info["last_reset_at"] <= now

    @pytest.mark.parametrize(
        ("days", "expected_end", "expected_next_reset"),
        [
            (30, _local_epoch(2026, 4, 20, 6, 0), None),
            (65, _local_epoch(2026, 5, 25, 6, 0), _local_epoch(2026, 4, 21, 6, 0)),
        ],
    )
    def test_trial_day_one_accumulate_variants(self, days, expected_end, expected_next_reset):
        now = _local_epoch(2026, 3, 19, 5, 59)
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode="accumulate",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.ends_at == expected_end
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 22, 6, 0)
        assert info["next_reset_at"] == expected_next_reset
        assert info["last_reset_at"] <= now

    @pytest.mark.parametrize(
        ("now", "days", "expected_end", "expected_anchor", "expected_next_reset"),
        [
            (
                _local_epoch(2026, 3, 18, 5, 59),
                31,
                _local_epoch(2026, 4, 18, 6, 0),
                _local_epoch(2026, 3, 18, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                _local_epoch(2026, 3, 18, 5, 59),
                65,
                _local_epoch(2026, 5, 22, 6, 0),
                _local_epoch(2026, 3, 18, 6, 0),
                _local_epoch(2026, 4, 17, 6, 0),
            ),
            (
                _local_epoch(2026, 3, 19, 5, 59),
                31,
                _local_epoch(2026, 4, 19, 6, 0),
                _local_epoch(2026, 3, 19, 6, 0),
                _local_epoch(2026, 4, 18, 6, 0),
            ),
            (
                _local_epoch(2026, 3, 19, 5, 59),
                65,
                _local_epoch(2026, 5, 23, 6, 0),
                _local_epoch(2026, 3, 19, 6, 0),
                _local_epoch(2026, 4, 18, 6, 0),
            ),
        ],
    )
    def test_trial_reset_variants(self, now, days, expected_end, expected_anchor, expected_next_reset):
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode="reset",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.ends_at == expected_end
        assert sub.balance_reset_anchor_at == expected_anchor
        assert info["next_reset_at"] == expected_next_reset
        assert info["last_reset_at"] <= now

    def test_trial_started_after_6am_and_reset_same_day_uses_next_day_anchor(self):
        start_at = _local_epoch(2026, 3, 18, 8, 0)
        now = _local_epoch(2026, 3, 18, 8, 30)
        existing = _make_demo_trial_subscription(start_at)

        sub, info = _simulate_extend(
            now,
            existing,
            days=30,
            upgrade_mode="reset",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 19, 6, 0)
        assert sub.ends_at == _local_epoch(2026, 4, 18, 6, 0)
        assert info["next_reset_at"] is None

    def test_trial_started_before_6am_but_reset_after_6am_uses_next_day_anchor(self):
        now = _local_epoch(2026, 3, 18, 7, 0)
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))

        sub, info = _simulate_extend(
            now,
            existing,
            days=30,
            upgrade_mode="reset",
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 19, 6, 0)
        assert sub.ends_at == _local_epoch(2026, 4, 18, 6, 0)
        assert info["next_reset_at"] is None

    def test_trial_full_duration_expires_at_exact_boundary(self):
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))
        at_expiry = existing.ends_at

        status = _compute_status_simple(existing, at_expiry)
        info = get_balance_reset_info(existing, at_expiry)

        assert status["status"] == "expired"
        assert status["active"] is False
        assert info["next_reset_at"] is None

    @pytest.mark.parametrize(
        ("now", "days", "upgrade_mode", "expected_end", "expected_next_reset"),
        [
            (
                _local_epoch(2026, 4, 5, 8, 0),
                65,
                "accumulate",
                _local_epoch(2026, 6, 10, 6, 0),
                _local_epoch(2026, 5, 6, 6, 0),
            ),
            (
                _local_epoch(2026, 6, 24, 8, 0),
                45,
                "reset",
                _local_epoch(2026, 8, 9, 6, 0),
                _local_epoch(2026, 7, 25, 6, 0),
            ),
        ],
    )
    def test_expired_trial_variants_become_fresh_subscription(
        self, now, days, upgrade_mode, expected_end, expected_next_reset
    ):
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode=upgrade_mode,
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.balance_reset_anchor_at == _align_to_next_6am(now, TZ)
        assert sub.ends_at == expected_end
        assert info["next_reset_at"] == expected_next_reset

    @pytest.mark.parametrize(
        ("days", "upgrade_mode", "expected_end", "expected_next_reset"),
        [
            (
                360,
                "reset",
                _local_epoch(2027, 4, 13, 6, 0),
                _local_epoch(2026, 5, 18, 6, 0),
            ),
            (
                75,
                "accumulate",
                _local_epoch(2026, 7, 2, 6, 0),
                _local_epoch(2026, 5, 18, 6, 0),
            ),
        ],
    )
    def test_expired_subscription_variants(self, days, upgrade_mode, expected_end, expected_next_reset):
        existing = _make_demo_active_subscription()
        now = _local_epoch(2026, 4, 17, 8, 0)

        sub, info = _simulate_extend(
            now,
            existing,
            days=days,
            upgrade_mode=upgrade_mode,
            plan="subscription",
        )

        assert sub.starts_at == now
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 4, 18, 6, 0)
        assert sub.ends_at == expected_end
        assert info["next_reset_at"] == expected_next_reset


class TestSubscriptionRouterFrozenTime:
    def test_extend_route_active_accumulate_preserves_cycle_and_skips_credit_regrant(
        self, monkeypatch
    ):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_active_subscription()
        routes, store, credits, events = _setup_subscription_route_world(
            monkeypatch, now, existing
        )

        form = routes.ExtendSubscriptionForm(
            plan="subscription",
            days=45,
            upgrade_mode="accumulate",
            note="accumulate 45d",
        )
        result = asyncio.run(
            routes.extend_subscription(
                _make_request(), "test-user", form, admin=SimpleNamespace(id="admin-1")
            )
        )

        sub = result["subscription"]
        info = result["balance_reset"]

        assert sub.starts_at == existing.starts_at
        assert sub.ends_at == _local_epoch(2026, 5, 17, 6, 0)
        assert sub.balance_reset_anchor_at == existing.balance_reset_anchor_at
        assert sub.balance_reset_last_at == existing.balance_reset_last_at
        assert info["next_reset_at"] == _local_epoch(2026, 4, 2, 6, 0)
        assert credits.set_calls == []
        assert events.calls[-1]["action"] == "extended"
        assert store.upsert_calls[-1].note == "accumulate 45d"

    def test_extend_route_active_reset_restarts_cycle_and_grants_balance(self, monkeypatch):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_active_subscription()
        routes, store, credits, events = _setup_subscription_route_world(
            monkeypatch, now, existing
        )

        form = routes.ExtendSubscriptionForm(
            plan="subscription",
            days=75,
            upgrade_mode="reset",
            note="reset 75d",
        )
        result = asyncio.run(
            routes.extend_subscription(
                _make_request(), "test-user", form, admin=SimpleNamespace(id="admin-1")
            )
        )

        sub = result["subscription"]
        info = result["balance_reset"]

        assert sub.starts_at == now
        assert sub.ends_at == _local_epoch(2026, 6, 1, 6, 0)
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 18, 6, 0)
        assert store.updated_balance_reset_last_at == _local_epoch(2026, 3, 18, 6, 0)
        assert info["next_reset_at"] == _local_epoch(2026, 4, 17, 6, 0)
        assert len(credits.set_calls) == 1
        assert credits.set_calls[0].credit == DEFAULT_SUBSCRIPTION_RESET_CREDIT
        assert events.calls[-1]["action"] == "extended"

    def test_extend_route_trial_accumulate_30_delays_first_reset(self, monkeypatch):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_trial_subscription(_local_epoch(2026, 3, 18, 5, 0))
        routes, store, credits, events = _setup_subscription_route_world(
            monkeypatch, now, existing
        )

        form = routes.ExtendSubscriptionForm(
            plan="subscription",
            days=30,
            upgrade_mode="accumulate",
            note="trial to paid accumulate 30d",
        )
        result = asyncio.run(
            routes.extend_subscription(
                _make_request(), "test-user", form, admin=SimpleNamespace(id="admin-1")
            )
        )

        sub = result["subscription"]
        info = result["balance_reset"]

        assert sub.starts_at == now
        assert sub.ends_at == _local_epoch(2026, 4, 20, 6, 0)
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 22, 6, 0)
        assert store.updated_balance_reset_last_at == _local_epoch(2026, 3, 22, 6, 0)
        assert info["next_reset_at"] is None
        assert info["last_reset_at"] <= now
        assert len(credits.set_calls) == 1
        assert credits.set_calls[0].credit == DEFAULT_SUBSCRIPTION_RESET_CREDIT
        assert events.calls[-1]["action"] == "extended"

    def test_upsert_route_active_same_plan_updates_without_credit_regrant(self, monkeypatch):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_active_subscription()
        routes, store, credits, events = _setup_subscription_route_world(
            monkeypatch, now, existing
        )

        form = routes.UpsertSubscriptionForm(
            plan="subscription",
            ends_at=_local_epoch(2026, 7, 1, 6, 0),
            note="manual update",
        )
        result = asyncio.run(
            routes.upsert_subscription(
                _make_request(path="/api/v1/subscriptions/test-user"),
                "test-user",
                form,
                admin=SimpleNamespace(id="admin-1"),
            )
        )

        sub = result["subscription"]
        info = result["balance_reset"]

        assert sub.starts_at == existing.starts_at
        assert sub.ends_at == _local_epoch(2026, 7, 1, 6, 0)
        assert sub.balance_reset_anchor_at == existing.balance_reset_anchor_at
        assert sub.balance_reset_last_at == existing.balance_reset_last_at
        assert info["next_reset_at"] == _local_epoch(2026, 4, 2, 6, 0)
        assert credits.set_calls == []
        assert events.calls[-1]["action"] == "updated"
        assert store.upsert_calls[-1].note == "manual update"

    def test_upsert_route_expired_subscription_renews_and_grants_balance(self, monkeypatch):
        now = _local_epoch(2026, 3, 18, 5, 59)
        existing = _make_demo_active_subscription()
        existing.ends_at = _local_epoch(2026, 3, 1, 6, 0)
        routes, store, credits, events = _setup_subscription_route_world(
            monkeypatch, now, existing
        )

        form = routes.UpsertSubscriptionForm(
            plan="subscription",
            ends_at=_local_epoch(2026, 4, 17, 6, 0),
            note="renew expired",
        )
        result = asyncio.run(
            routes.upsert_subscription(
                _make_request(path="/api/v1/subscriptions/test-user"),
                "test-user",
                form,
                admin=SimpleNamespace(id="admin-1"),
            )
        )

        sub = result["subscription"]
        info = result["balance_reset"]

        assert sub.starts_at == now
        assert sub.ends_at == _local_epoch(2026, 4, 17, 6, 0)
        assert sub.balance_reset_anchor_at == _local_epoch(2026, 3, 18, 6, 0)
        assert store.updated_balance_reset_last_at == _local_epoch(2026, 3, 18, 6, 0)
        assert info["next_reset_at"] is None
        assert len(credits.set_calls) == 1
        assert credits.set_calls[0].credit == DEFAULT_SUBSCRIPTION_RESET_CREDIT
        assert events.calls[-1]["action"] == "renewed"
