from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Tuple, Dict, Any
from zoneinfo import ZoneInfo

from open_webui.models.subscriptions import UserSubscriptionModel


DEFAULT_SUBSCRIPTION_TIMEZONE = "Asia/Shanghai"
DEFAULT_RESET_TIME_OF_DAY_SECONDS = 6 * 60 * 60
DEFAULT_SUBSCRIPTION_RESET_CREDIT = Decimal("256")
DEFAULT_TRIAL_RESET_CREDIT = Decimal("8")
DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS = 30
DEFAULT_TRIAL_RESET_INTERVAL_DAYS = 1
DEFAULT_TRIAL_DAYS = 3


def get_timezone_name(subscription: Optional[UserSubscriptionModel]) -> str:
    return (subscription.timezone if subscription else None) or DEFAULT_SUBSCRIPTION_TIMEZONE


def _get_tz(tz_name: str):
    try:
        return ZoneInfo(tz_name or DEFAULT_SUBSCRIPTION_TIMEZONE)
    except Exception:
        return ZoneInfo(DEFAULT_SUBSCRIPTION_TIMEZONE)


def _to_tz_dt(epoch_seconds: int, tz_name: str) -> datetime:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).astimezone(_get_tz(tz_name))


def _to_epoch_seconds(dt: datetime) -> int:
    return int(dt.astimezone(timezone.utc).timestamp())


def _align_to_next_6am(epoch_seconds: int, tz_name: str) -> int:
    dt = _to_tz_dt(epoch_seconds, tz_name)
    day_start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    boundary = day_start + timedelta(seconds=DEFAULT_RESET_TIME_OF_DAY_SECONDS)
    target = boundary if dt <= boundary else boundary + timedelta(days=1)
    return _to_epoch_seconds(target)


def get_effective_reset_credit(subscription: UserSubscriptionModel) -> Optional[Decimal]:
    if not subscription:
        return None

    reset_credit = subscription.balance_reset_credit
    if reset_credit is not None and reset_credit > 0:
        return Decimal(reset_credit)

    plan_l = (subscription.plan or "").strip().lower()

    if plan_l == "trial":
        return DEFAULT_TRIAL_RESET_CREDIT

    if plan_l:
        return DEFAULT_SUBSCRIPTION_RESET_CREDIT

    return None


def get_default_reset_credit_for_plan(plan: str) -> Decimal:
    if (plan or "").strip().lower() == "trial":
        return DEFAULT_TRIAL_RESET_CREDIT
    return DEFAULT_SUBSCRIPTION_RESET_CREDIT


def get_default_reset_interval_for_plan(plan: str) -> int:
    if (plan or "").strip().lower() == "trial":
        return DEFAULT_TRIAL_RESET_INTERVAL_DAYS
    return DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS


def _compute_interval_days_period(
    anchor_at: int, now: int, interval_days: int
) -> Tuple[int, int]:
    interval_seconds = int(interval_days) * 86400
    if interval_seconds <= 0:
        return (anchor_at, anchor_at)

    if now < anchor_at:
        return (anchor_at, anchor_at + interval_seconds)

    periods_passed = (now - anchor_at) // interval_seconds
    current_start = anchor_at + periods_passed * interval_seconds
    return (current_start, current_start + interval_seconds)


def get_balance_reset_schedule(
    subscription: Optional[UserSubscriptionModel], now: int
) -> Optional[Dict[str, Any]]:
    if not subscription:
        return None

    tz_name = get_timezone_name(subscription)
    plan_l = (subscription.plan or "").strip().lower()

    interval_days_raw = subscription.balance_reset_interval_days
    if interval_days_raw is not None:
        interval_days = int(interval_days_raw)
    elif plan_l == "trial":
        interval_days = DEFAULT_TRIAL_RESET_INTERVAL_DAYS
    else:
        interval_days = DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS

    anchor_at = int(getattr(subscription, "balance_reset_anchor_at", 0) or 0)
    if anchor_at <= 0:
        anchor_at = _align_to_next_6am(int(subscription.starts_at or now), tz_name)
    current_start, next_start = _compute_interval_days_period(anchor_at, now, interval_days)

    return {
        "kind": "days",
        "timezone": tz_name,
        "interval_days": int(interval_days),
        "time_of_day_seconds": int(DEFAULT_RESET_TIME_OF_DAY_SECONDS),
        "anchor_at": int(anchor_at),
        "period_start_at": int(current_start),
        "next_reset_at": int(next_start),
    }


def get_balance_reset_info(
    subscription: Optional[UserSubscriptionModel], now: int
) -> Optional[Dict[str, Any]]:
    if not subscription:
        return None

    reset_credit = get_effective_reset_credit(subscription)
    if reset_credit is None or reset_credit <= 0:
        return None

    schedule = get_balance_reset_schedule(subscription, now)
    if not schedule:
        return None

    next_reset_at_raw = schedule.get("next_reset_at")
    next_reset_at = next_reset_at_raw
    if (
        next_reset_at is not None
        and subscription.ends_at
        and int(next_reset_at) >= int(subscription.ends_at)
    ):
        next_reset_at = None

    return {
        "kind": schedule.get("kind"),
        "timezone": schedule.get("timezone"),
        "interval_days": schedule.get("interval_days"),
        "time_of_day_seconds": schedule.get("time_of_day_seconds"),
        "anchor_at": schedule.get("anchor_at"),
        "reset_credit": reset_credit,
        "mode": "reset_to",
        "last_reset_at": min(subscription.balance_reset_last_at, now) if subscription.balance_reset_last_at is not None else None,
        "period_start_at": schedule.get("period_start_at"),
        "next_reset_at": next_reset_at,
        "next_reset_at_raw": next_reset_at_raw,
    }


def end_date_to_epoch(ends_on: str, tz_name: str = DEFAULT_SUBSCRIPTION_TIMEZONE) -> int:
    """``YYYY-MM-DD`` -> that day at the 06:00 reset time in ``tz_name``."""
    day = datetime.strptime(ends_on, "%Y-%m-%d")
    local = datetime(day.year, day.month, day.day, tzinfo=_get_tz(tz_name)) + timedelta(
        seconds=DEFAULT_RESET_TIME_OF_DAY_SECONDS
    )
    return _to_epoch_seconds(local)


def compute_end_date_schedule(ends_at: int, now: int, interval_days: int) -> Dict[str, Any]:
    """Re-anchor the reset schedule backward from a new end.

    Boundaries fall at ``ends_at``, ``ends_at - interval``, ... and the new
    anchor is the latest boundary at or before ``now``, so the subscription's
    last period ends exactly at ``ends_at``. The next reset is the first
    boundary after ``now`` (``None`` when that boundary is the end itself).
    """
    ends_at = int(ends_at)
    now = int(now)
    interval_seconds = max(1, int(interval_days or DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS)) * 86400
    if ends_at <= now:
        raise ValueError("ends_at must be after now")
    steps = -(-(ends_at - now) // interval_seconds)
    anchor_at = ends_at - steps * interval_seconds
    period_end_at = anchor_at + interval_seconds
    return {
        "ends_at": ends_at,
        "anchor_at": anchor_at,
        "period_start_at": anchor_at,
        "period_end_at": period_end_at,
        "next_reset_at": period_end_at if period_end_at < ends_at else None,
        "interval_days": interval_seconds // 86400,
    }
