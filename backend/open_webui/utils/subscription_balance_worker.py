import asyncio
import logging
import time
from decimal import Decimal

import sqlalchemy as sa

from open_webui.env import GLOBAL_LOG_LEVEL
from open_webui.internal.db import get_db
from open_webui.models.credits import Credits, SetCreditForm, SetCreditFormDetail
from open_webui.models.subscriptions import (
    UserSubscription,
    UserSubscriptionModel,
    UserSubscriptions,
)
from open_webui.models.users import User
from open_webui.utils.subscription_schedule import get_balance_reset_info

logger = logging.getLogger(__name__)
logger.setLevel(GLOBAL_LOG_LEVEL)

DEFAULT_SUBSCRIPTION_RECONCILE_INTERVAL_SECONDS = 30


def reconcile_subscription_balance_once(now: int | None = None) -> dict[str, int]:
    now = int(now or time.time())

    reset_count = 0
    expired_clear_count = 0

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

        UserSubscriptions.mark_credit_cleared(user_id=subscription.user_id, at=now)

    if reset_count or expired_clear_count:
        logger.info(
            "[subscription_balance_worker] reset=%s expired_clear=%s",
            reset_count,
            expired_clear_count,
        )

    return {
        "active_count": len(active_rows),
        "expired_pending_count": len(expired_rows),
        "reset_count": reset_count,
        "expired_clear_count": expired_clear_count,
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
