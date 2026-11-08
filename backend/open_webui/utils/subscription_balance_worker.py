import asyncio
import logging
import time
from decimal import Decimal

import sqlalchemy as sa

from open_webui.env import GLOBAL_LOG_LEVEL
from open_webui.internal.db import get_db
from open_webui.models.credits import Credits, SetCreditForm, SetCreditFormDetail
from open_webui.models.subscriptions import (
    ResetCards,
    SubscriptionEvents,
    UserSubscription,
    UserSubscriptionModel,
    UserSubscriptions,
)
from open_webui.models.users import User
from open_webui.utils.subscription_schedule import get_balance_reset_info

logger = logging.getLogger(__name__)
logger.setLevel(GLOBAL_LOG_LEVEL)

DEFAULT_SUBSCRIPTION_RECONCILE_INTERVAL_SECONDS = 30


def reset_cards_expire_at(subscription: UserSubscriptionModel, balance_info: dict | None) -> int | None:
    """Every card expires when the current period ends (or the subscription, if sooner)."""
    if not balance_info:
        return None
    period_end = balance_info.get("next_reset_at_raw")
    if period_end is None:
        return int(subscription.ends_at)
    return min(int(period_end), int(subscription.ends_at))


def grant_period_reset_cards(
    subscription: UserSubscriptionModel,
    balance_info: dict,
    now: int,
    *,
    admin_id: str | None = None,
    source: str = "period",
) -> int:
    """Claim the period once and set the card counter to ``reset_cards_per_period``.

    The new count replaces what was left (subscription or admin cards), so
    cards never carry over into another period. Only the counter and the
    claim marker change; anchor, period, next reset and
    ``balance_reset_last_at`` are left as they are. Returns the new count.
    """
    period_start_at = int(balance_info.get("period_start_at") or 0)
    if period_start_at <= 0:
        return 0
    granted_at = subscription.reset_cards_granted_at
    if granted_at is not None and int(granted_at) >= period_start_at:
        return 0

    result = UserSubscriptions.claim_period_reset_cards(
        user_id=subscription.user_id,
        period_start_at=period_start_at,
        active_after=now,
    )
    if result is None or (result["count"] <= 0 and result["replaced"] <= 0):
        return 0

    SubscriptionEvents.create_event(
        user_id=subscription.user_id,
        admin_id=admin_id,
        action="reset_cards_granted",
        old={"reset_cards": result["replaced"]},
        new={
            "reset_cards": result["count"],
            "count": result["count"],
            "source": source,
            "plan": subscription.plan,
            "period_start_at": period_start_at,
            "expires_at": reset_cards_expire_at(subscription, balance_info),
        },
        note=None,
    )
    return result["count"]


def ensure_period_claimed(subscription: UserSubscriptionModel, now: int) -> None:
    """Run this period's card claim now if the worker has not reached it yet.

    Called before an admin adds cards, so the period-start replace cannot
    land after the grant and wipe it.
    """
    if not (now < subscription.ends_at):
        return
    info = get_balance_reset_info(subscription, now)
    period_start_at = int((info or {}).get("period_start_at") or 0)
    if 0 < period_start_at <= now:
        grant_period_reset_cards(subscription, info, now)


def set_reset_card_policy(
    subscription: UserSubscriptionModel,
    count: int,
    now: int,
    *,
    admin_id: str | None = None,
    note: str | None = None,
) -> bool:
    """Set ``reset_cards_per_period``; it is used from the next period start.

    The cards held now are left as they are. Only the count changes; the
    subscription cycle is untouched. Returns whether the count changed.
    """
    old_count = int(subscription.reset_cards_per_period or 0)
    new_count = max(0, int(count))
    if new_count == old_count:
        return False
    UserSubscriptions.set_reset_cards_per_period(subscription.user_id, new_count)
    SubscriptionEvents.create_event(
        user_id=subscription.user_id,
        admin_id=admin_id,
        action="reset_cards_policy_updated",
        old={"reset_cards_per_period": old_count},
        new={"reset_cards_per_period": new_count},
        note=note,
    )
    return True


def reconcile_subscription_balance_once(now: int | None = None) -> dict[str, int]:
    now = int(now or time.time())

    reset_count = 0
    expired_clear_count = 0
    card_grant_count = 0

    with get_db() as db:
        subscriptions = db.query(UserSubscription).filter(
            UserSubscription.user_id.in_(sa.select(User.id))
        )
        active_rows = (
            subscriptions
            .filter(UserSubscription.ends_at > now)
            .all()
        )
        expired_rows = (
            subscriptions
            .filter(UserSubscription.ends_at <= now)
            .filter(
                sa.or_(
                    UserSubscription.credit_cleared_at.is_(None),
                    UserSubscription.credit_cleared_at < UserSubscription.ends_at,
                )
            )
            .all()
        )

    for row in active_rows:
        try:
            subscription = UserSubscriptionModel.model_validate(row)
        except Exception:
            continue

        balance_info = get_balance_reset_info(subscription, now)
        if not balance_info:
            continue

        period_start_at = int(balance_info.get("period_start_at") or 0)
        reset_credit = balance_info.get("reset_credit")
        mode = balance_info.get("mode") or "reset_to"

        if period_start_at <= 0 or reset_credit is None or reset_credit <= 0:
            continue

        # Skip if the period hasn't started yet (future anchor, e.g. trial→paid accumulate)
        if period_start_at > now:
            continue

        # Cards have their own claim, so a period whose balance was already
        # reset (manual reset, crash between claims) still replaces them.
        try:
            if grant_period_reset_cards(subscription, balance_info, now) > 0:
                card_grant_count += 1
        except Exception:
            logger.exception(
                "[subscription_balance_worker] reset card grant failed for user_id=%s",
                subscription.user_id,
            )

        updated = UserSubscriptions.update_balance_reset_last_at_if_older(
            user_id=subscription.user_id,
            new_at=period_start_at,
            must_be_older_than=period_start_at,
            active_after=now,
        )
        if not updated:
            continue

        credit_now = Credits.init_credit_by_user_id(user_id=subscription.user_id)

        if mode == "top_up_to":
            new_credit = (
                credit_now.credit
                if credit_now.credit is not None
                and credit_now.credit > Decimal(reset_credit)
                else Decimal(reset_credit)
            )
        else:
            new_credit = Decimal(reset_credit)

        Credits.set_credit_by_user_id(
            SetCreditForm(
                user_id=subscription.user_id,
                credit=new_credit,
                detail=SetCreditFormDetail(
                    api_path="",
                    api_params={
                        "reason": "subscription_balance_reset",
                        "plan": subscription.plan,
                        "kind": balance_info.get("kind"),
                        "interval_days": balance_info.get("interval_days"),
                        "interval_months": balance_info.get("interval_months"),
                        "time_of_day_seconds": balance_info.get("time_of_day_seconds"),
                        "reset_credit": str(reset_credit),
                        "mode": mode,
                        "period_start_at": period_start_at,
                    },
                    desc="subscription balance reset",
                ),
            )
        )
        reset_count += 1

    for row in expired_rows:
        # Recheck after the batch read, just as the active reset claim does.
        if UserSubscriptions.get_subscription_by_user_id(row.user_id) is None:
            continue
        try:
            subscription = UserSubscriptionModel.model_validate(row)
        except Exception:
            continue

        credit = Credits.get_credit_by_user_id(user_id=subscription.user_id)
        if credit and credit.credit is not None and credit.credit != 0:
            Credits.set_credit_by_user_id(
                SetCreditForm(
                    user_id=subscription.user_id,
                    credit=Decimal("0"),
                    detail=SetCreditFormDetail(
                        api_path="",
                        api_params={"reason": "subscription_expired"},
                        desc="subscription expired: clear credit",
                    ),
                )
            )
            expired_clear_count += 1

        # Cards end with the subscription (they are unusable without one
        # anyway, so a failure here must not block the credit clear).
        try:
            ResetCards.clear(subscription.user_id)
        except Exception:
            logger.exception(
                "[subscription_balance_worker] reset card clear failed for user_id=%s",
                subscription.user_id,
            )
        UserSubscriptions.mark_credit_cleared(user_id=subscription.user_id, at=now)

    if reset_count or expired_clear_count or card_grant_count:
        logger.info(
            "[subscription_balance_worker] reset=%s expired_clear=%s card_grants=%s",
            reset_count,
            expired_clear_count,
            card_grant_count,
        )

    return {
        "active_count": len(active_rows),
        "expired_pending_count": len(expired_rows),
        "reset_count": reset_count,
        "expired_clear_count": expired_clear_count,
        "card_grant_count": card_grant_count,
    }


async def periodic_subscription_balance_reconcile(
    interval_seconds: int = DEFAULT_SUBSCRIPTION_RECONCILE_INTERVAL_SECONDS,
) -> None:
    interval_seconds = max(1, int(interval_seconds or 1))

    while True:
        try:
            await asyncio.to_thread(reconcile_subscription_balance_once)
        except Exception:
            logger.exception("[subscription_balance_worker] reconcile failed")
        await asyncio.sleep(interval_seconds)
