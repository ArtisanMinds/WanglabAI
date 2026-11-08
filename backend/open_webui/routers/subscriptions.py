import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from open_webui.constants import ERROR_MESSAGES
from open_webui.models.credits import Credits, SetCreditForm, SetCreditFormDetail
from open_webui.models.subscriptions import (
    ResetCards,
    SubscriptionEventModel,
    SubscriptionEvents,
    UserSubscription,
    UserSubscriptionModel,
    UserSubscriptions,
)
from open_webui.models.users import Users
from open_webui.models.users import User as UserTable
from open_webui.internal.db import get_db
from open_webui.utils.auth import get_admin_user, get_verified_user
from open_webui.utils.subscription_balance_worker import (
    ensure_period_claimed,
    grant_period_reset_cards,
    reset_cards_expire_at,
    set_reset_card_policy,
)
from open_webui.utils.user_tags import MAX_USER_TAG_LENGTH, find_users_with_tag, normalize_user_tag
from open_webui.utils.subscription_schedule import (
    DEFAULT_SUBSCRIPTION_RESET_CREDIT,
    DEFAULT_TRIAL_RESET_CREDIT,
    DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS,
    DEFAULT_TRIAL_RESET_INTERVAL_DAYS,
    DEFAULT_TRIAL_DAYS,
    compute_end_date_schedule,
    end_date_to_epoch,
    get_balance_reset_info,
    get_default_reset_credit_for_plan,
    get_default_reset_interval_for_plan,
)
import sqlalchemy as sa


router = APIRouter()
PAGE_ITEM_COUNT = 30
SECONDS_PER_DAY = 86400
MAX_RESET_CARDS_PER_PERIOD = 100
MAX_RESET_CARD_GRANT = 1000
# Latest end date the admin "set end date" option accepts (the UI's 永久).
MAX_SUBSCRIPTION_END_DATE = "2099-12-31"
USER_TAG_PREVIEW_LIMIT = 200


def _dump_model(obj: Optional[BaseModel]) -> Optional[dict]:
    if obj is None:
        return None
    try:
        return obj.model_dump(mode="json")
    except Exception:
        return None


def _get_lang_from_request(request: Request) -> str:
    try:
        lang = (
            request.query_params.get("lang")
            or request.headers.get("x-webui-lang")
            or request.headers.get("accept-language")
            or ""
        )
        return lang.split(",", 1)[0].strip()
    except Exception:
        return ""


def _is_zh(lang: str) -> bool:
    return (lang or "").lower().startswith("zh")


def _t(lang: str, zh: str, en: str) -> str:
    return zh if _is_zh(lang) else en


def _epoch_now() -> int:
    return int(time.time())


def _get_tz(tz: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo(tz or "Asia/Shanghai")
    except Exception:
        return ZoneInfo("Asia/Shanghai")


def _to_tz_dt(epoch_seconds: int, tz: str) -> datetime:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).astimezone(_get_tz(tz))


def _to_epoch_seconds(dt: datetime) -> int:
    return int(dt.astimezone(timezone.utc).timestamp())


def _ceil_div(a: int, b: int) -> int:
    if b == 0:
        return 0
    return -(-int(a) // int(b))


def _next_6am_epoch(now: int, tz: str) -> int:
    dt = _to_tz_dt(now, tz)
    day_start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    boundary = day_start + timedelta(hours=6)
    target = boundary if dt <= boundary else boundary + timedelta(days=1)
    return _to_epoch_seconds(target)


def _format_epoch(epoch_seconds: int, tz: str) -> str:
    try:
        return _to_tz_dt(epoch_seconds, tz).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(epoch_seconds)


def _maybe_apply_subscription_initial_balance(
    user_id: str,
    sub: Optional[UserSubscriptionModel],
    now: int,
    *,
    reason: str,
) -> None:
    if not sub:
        return

    if not (now < sub.ends_at):
        return

    balance_info = get_balance_reset_info(sub, now)
    if not balance_info:
        return

    period_start_at = int(balance_info.get("period_start_at") or 0)
    reset_credit = balance_info.get("reset_credit")
    if period_start_at <= 0 or reset_credit is None or reset_credit <= 0:
        return

    UserSubscriptions.update_balance_reset_last_at(user_id=user_id, at=period_start_at)

    Credits.init_credit_by_user_id(user_id=user_id)
    new_credit = Decimal(reset_credit)

    Credits.set_credit_by_user_id(
        SetCreditForm(
            user_id=user_id,
            credit=new_credit,
            detail=SetCreditFormDetail(
                api_path="",
                api_params={
                    "reason": reason,
                    "plan": sub.plan,
                    "kind": balance_info.get("kind"),
                    "interval_days": balance_info.get("interval_days"),
                    "interval_months": balance_info.get("interval_months"),
                    "time_of_day_seconds": balance_info.get("time_of_day_seconds"),
                    "reset_credit": str(reset_credit),
                    "mode": "reset_to",
                    "period_start_at": period_start_at,
                },
                desc=f"subscription: {reason}",
            ),
        )
    )


def _reset_card_summary(user_id: Optional[str], sub: Optional[UserSubscriptionModel], now: int) -> dict:
    """Cards usable now and when they all expire (the current period end).

    Without an active subscription cards cannot be used, so they count as 0.
    """
    if not user_id or not sub or not (now < sub.ends_at):
        return {"count": 0, "expires_at": None}
    count = ResetCards.get(user_id)
    expires_at = reset_cards_expire_at(sub, get_balance_reset_info(sub, now)) if count > 0 else None
    return {"count": count, "expires_at": expires_at}


def _apply_reset_card_policy(
    user_id: str,
    previous: Optional[UserSubscriptionModel],
    now: int,
    *,
    new_period: bool,
    admin_id: Optional[str],
) -> None:
    """Set the card counter for a new period after a subscription write.

    A new period (creation, renewal, plan change, reset mode) claims its
    period now, keyed by the period start the balance helper used, and sets
    the counter to ``reset_cards_per_period`` (replacing what was left). A
    count edit inside the running period is used from the next period start.
    Neither path changes the subscription cycle.
    """
    if not new_period:
        return
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    if not sub or not (now < sub.ends_at):
        return
    info = get_balance_reset_info(sub, now)
    if int((info or {}).get("period_start_at") or 0) <= 0:
        return
    grant_period_reset_cards(sub, info, now, admin_id=admin_id, source="subscription_applied")


def _compute_status(
    sub: Optional[UserSubscriptionModel], now: int, lang: str, user_id: Optional[str] = None
) -> dict:
    cards = _reset_card_summary(user_id or (sub.user_id if sub else None), sub, now)
    card_fields = {"reset_cards": cards["count"], "reset_cards_expires_at": cards["expires_at"]}
    if not sub:
        return {
            "timezone": "Asia/Shanghai",
            "now": now,
            "status": "none",
            "active": False,
            "expired": False,
            "remaining_seconds": 0,
            "message": _t(lang, "未开通订阅。", "No active subscription."),
            "subscription": None,
            "balance_reset": None,
            **card_fields,
        }

    active = now < sub.ends_at
    expired = sub.ends_at <= now
    remaining = max(0, sub.ends_at - now)
    status = "active" if active else "expired"

    balance_reset = get_balance_reset_info(sub, now)

    tz_value = sub.timezone or "Asia/Shanghai"
    plan_l = ((sub.plan if sub else "") or "").strip().lower()

    if status == "expired":
        ends_str = _format_epoch(sub.ends_at, tz_value)
        if plan_l == "trial":
            message = _t(
                lang,
                f"试用已结束（结束：{ends_str}）。",
                f"Trial ended at {ends_str}.",
            )
        else:
            message = _t(
                lang,
                f"订阅已到期（到期：{ends_str}），联系管理员续约。",
                f"Subscription expired (ended at {ends_str}), contact admin to renew.",
            )
    else:
        if plan_l == "trial":
            message = _t(lang, "试用中。", "Trial active.")
        else:
            message = _t(lang, "订阅有效。", "Subscription active.")

    return {
        "timezone": tz_value,
        "now": now,
        "status": status,
        "active": active,
        "expired": expired,
        "remaining_seconds": remaining,
        "message": message,
        "subscription": sub,
        "balance_reset": balance_reset,
        **card_fields,
    }


class SubscriptionStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    timezone: str
    now: int
    status: str
    active: bool
    expired: bool
    remaining_seconds: int
    message: str
    subscription: Optional[UserSubscriptionModel] = None
    balance_reset: Optional[dict] = None
    reset_cards: int = 0
    reset_cards_expires_at: Optional[int] = None


class UpsertSubscriptionForm(BaseModel):
    plan: str = Field(default="custom")
    starts_at: Optional[int] = Field(default=None, gt=0)
    ends_at: int = Field(gt=0)
    timezone: str = Field(default="Asia/Shanghai")
    balance_reset_interval_days: Optional[int] = Field(default=None, ge=0)
    balance_reset_credit: Optional[Decimal] = Field(default=None, ge=0)
    balance_reset_mode: Optional[str] = Field(default="reset_to")
    reset_cards_per_period: Optional[int] = Field(
        default=None, ge=0, le=MAX_RESET_CARDS_PER_PERIOD
    )
    note: Optional[str] = None


class ExtendSubscriptionForm(BaseModel):
    plan: Optional[str] = None
    months: Optional[int] = Field(default=None, ge=1)
    days: Optional[int] = Field(default=None, ge=1)
    timezone: Optional[str] = None
    balance_reset_interval_days: Optional[int] = Field(default=None, ge=0)
    balance_reset_credit: Optional[Decimal] = Field(default=None, ge=0)
    balance_reset_mode: Optional[str] = None
    upgrade_mode: Optional[str] = None
    reset_cards_per_period: Optional[int] = Field(
        default=None, ge=0, le=MAX_RESET_CARDS_PER_PERIOD
    )
    # Set the end date instead of adding time (exclusive with months/days).
    ends_on: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    note: Optional[str] = None

    @model_validator(mode="after")
    def _validate_duration(self):
        if self.ends_on is not None:
            if self.months or self.days:
                raise ValueError("ends_on cannot be combined with months or days")
            try:
                datetime.strptime(self.ends_on, "%Y-%m-%d")
            except ValueError:
                raise ValueError("ends_on must be a valid YYYY-MM-DD date")
            return self
        if not self.months and not self.days:
            raise ValueError("months or days must be specified")
        return self


class SubscriptionEventAdminModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="allow")

    id: str
    user_id: str
    username: Optional[str] = None
    email: Optional[str] = None
    aliases: Optional[str] = None
    user_tags: Optional[str] = None
    admin_id: Optional[str] = None
    admin_username: Optional[str] = None
    action: str
    old: Optional[dict] = None
    new: Optional[dict] = None
    note: Optional[str] = None
    created_at: int


class SubscriptionEventsListResponse(BaseModel):
    total: int
    results: list[SubscriptionEventAdminModel]


@router.get("/admin/events", response_model=SubscriptionEventsListResponse)
def list_all_subscription_events(
    query: Optional[str] = None,
    page: Optional[int] = None,
    limit: Optional[int] = None,
    action: Optional[str] = None,
    start_time: Optional[int] = None,
    end_time: Optional[int] = None,
    _=Depends(get_admin_user),
):
    page = page or 1
    limit = limit or PAGE_ITEM_COUNT
    offset = (page - 1) * limit

    user_ids: Optional[list[str]] = None
    note_query: Optional[str] = None
    if query:
        users = Users.get_users(filter={"query": query})
        user_map = {user.id: user.name for user in users.get("users", [])}
        user_ids = list(user_map.keys()) if user_map else None
        note_query = query

    events = SubscriptionEvents.list_events_by_page(
        user_ids=user_ids,
        note_query=note_query,
        action=action,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
    total = SubscriptionEvents.count_events(
        user_ids=user_ids, note_query=note_query, action=action, start_time=start_time, end_time=end_time
    )

    ids: set[str] = set()
    for ev in events:
        if ev.user_id:
            ids.add(ev.user_id)
        if ev.admin_id:
            ids.add(ev.admin_id)

    id_to_user: dict[str, dict[str, str]] = {}
    if ids:
        users = Users.get_users(filter={"user_ids": list(ids)})
        id_to_user = {
            user.id: {
                "name": user.name or "",
                "email": user.email or "",
                "aliases": user.aliases or "",
                "user_tags": user.user_tags or "",
            }
            for user in users.get("users", [])
        }

    results: list[SubscriptionEventAdminModel] = []
    for ev in events:
        user_info = id_to_user.get(ev.user_id, {})
        admin_info = id_to_user.get(ev.admin_id, {}) if ev.admin_id else {}
        results.append(
            SubscriptionEventAdminModel(
                **ev.model_dump(mode="json"),
                username=user_info.get("name", ""),
                email=user_info.get("email", ""),
                aliases=user_info.get("aliases", ""),
                user_tags=user_info.get("user_tags", ""),
                admin_username=admin_info.get("name", "") if ev.admin_id else "",
            )
        )

    return {"total": total, "results": results}


class DeleteSubscriptionEventsForm(BaseModel):
    timestamp: int = Field(gt=0)


class DeleteSubscriptionEventsResponse(BaseModel):
    affect_rows: int


@router.delete("/admin/events", response_model=DeleteSubscriptionEventsResponse)
async def delete_subscription_events(
    form_data: DeleteSubscriptionEventsForm, _=Depends(get_admin_user)
) -> DeleteSubscriptionEventsResponse:
    return DeleteSubscriptionEventsResponse(
        affect_rows=SubscriptionEvents.delete_events_before_timestamp(form_data.timestamp)
    )


class SubscriptionStatisticRequest(BaseModel):
    start_time: int = Field(gt=0)
    end_time: int = Field(gt=0)
    query: Optional[str] = None
    group_id: Optional[str] = None


@router.post("/admin/statistics")
def get_subscription_statistics(
    form_data: SubscriptionStatisticRequest, _=Depends(get_admin_user)
):
    user_filter = {}
    if form_data.query:
        user_filter["query"] = form_data.query
    if form_data.group_id:
        user_filter["group_ids"] = [form_data.group_id]

    user_ids: Optional[list[str]] = None
    if user_filter:
        users = Users.get_users(filter=user_filter)
        user_ids = [user.id for user in users.get("users", [])]
        if not user_ids:
            return {
                "total_events": 0,
                "action_pie": [],
                "plan_pie": [],
                "status_counts": {"active": 0, "trial": 0, "pending": 0, "expired": 0, "none": 0},
                "active_plan_pie": [],
                "soon_expire_7d_count": 0,
                "soon_expire_15d_count": 0,
            }

    events = SubscriptionEvents.get_events_by_time(
        form_data.start_time, form_data.end_time, user_ids=user_ids
    )

    action_counts = defaultdict(int)
    plan_counts = defaultdict(int)
    for ev in events:
        action_counts[ev.action] += 1
        plan = None
        try:
            plan = (ev.new or {}).get("plan") or (ev.old or {}).get("plan")
        except Exception:
            plan = None
        if plan:
            plan_counts[str(plan)] += 1

    now = _epoch_now()
    soon_expire_7d = now + 7 * 86400
    soon_expire_15d = now + 15 * 86400
    with get_db() as db:
        user_q = db.query(UserTable.id)
        if user_ids is not None:
            user_q = user_q.filter(UserTable.id.in_(user_ids))
        active = UserSubscription.ends_at > now
        trial = sa.func.lower(UserSubscription.plan) == "trial"
        count_subs = sa.func.count(UserSubscription.id)
        counts = (
            user_q.outerjoin(UserSubscription, UserSubscription.user_id == UserTable.id)
            .with_entities(
                sa.func.count(UserTable.id).label("total_users"),
                count_subs.label("total_subs"),
                count_subs.filter(active, ~trial).label("active"),
                count_subs.filter(active, trial).label("trial"),
                count_subs.filter(UserSubscription.ends_at <= now).label("expired"),
                count_subs.filter(active, UserSubscription.ends_at <= soon_expire_7d).label("soon_7d"),
                count_subs.filter(active, UserSubscription.ends_at <= soon_expire_15d).label("soon_15d"),
            )
            .one()
        )

        plan_rows = (
            db.query(UserSubscription.plan, count_subs)
            .filter(active, UserSubscription.user_id.in_(user_q.statement))
            .group_by(UserSubscription.plan)
            .all()
        )
        active_plan_pie = [
            {"name": str(plan or ""), "value": int(count or 0)}
            for plan, count in (plan_rows or [])
            if plan
        ]

    return {
        "total_events": len(events),
        "action_pie": [
            {"name": action, "value": total} for action, total in action_counts.items()
        ],
        "plan_pie": [{"name": plan, "value": total} for plan, total in plan_counts.items()],
        "status_counts": {
            "active": int(counts.active),
            "trial": int(counts.trial),
            "pending": 0,
            "expired": int(counts.expired),
            "none": max(0, int(counts.total_users - counts.total_subs)),
        },
        "active_plan_pie": active_plan_pie,
        "soon_expire_7d_count": int(counts.soon_7d),
        "soon_expire_15d_count": int(counts.soon_15d),
    }


############################
# Batch by 分组 (user.user_tags; not permission groups)
############################


class UserTagForm(BaseModel):
    tag: str = Field(min_length=1, max_length=MAX_USER_TAG_LENGTH)


class UserTagGrantForm(UserTagForm):
    count: int = Field(ge=1, le=MAX_RESET_CARD_GRANT)
    note: Optional[str] = Field(default=None, max_length=500)
    expected_users: Optional[int] = Field(default=None, ge=0)


class UserTagPolicyForm(UserTagForm):
    reset_cards_per_period: int = Field(ge=0, le=MAX_RESET_CARDS_PER_PERIOD)
    expected_users: Optional[int] = Field(default=None, ge=0)


def _tag_members(tag: str) -> list:
    tag = normalize_user_tag(tag)
    if not tag:
        raise HTTPException(status_code=400, detail="tag is required")
    with get_db() as db:
        return find_users_with_tag(db, tag)


def _check_expected(expected: Optional[int], actual: int, lang: str) -> None:
    if expected is not None and expected != actual:
        raise HTTPException(
            status_code=409,
            detail=_t(
                lang,
                f"分组成员已变化（预览 {expected} 人，现在 {actual} 人），请重新预览。",
                f"The group changed (previewed {expected}, now {actual}); preview again.",
            ),
        )


def _subscriptions_by_user(user_ids: list[str], now: int) -> dict[str, UserSubscription]:
    if not user_ids:
        return {}
    with get_db() as db:
        return {
            row.user_id: row
            for row in db.query(UserSubscription).filter(UserSubscription.user_id.in_(user_ids)).all()
        }


def _user_brief(row) -> dict:
    return {"id": row.id, "name": row.name or "", "email": row.email or ""}


@router.post("/admin/user-tags/preview")
def preview_user_tag(form_data: UserTagForm, _=Depends(get_admin_user)):
    """Users whose 分组 equals ``tag`` exactly, with their subscription state.

    ``skipped_users`` lists members without an active subscription; a card
    grant skips them because cards only live inside an active period.
    """
    now = _epoch_now()
    members = _tag_members(form_data.tag)
    subs = _subscriptions_by_user([row.id for row in members], now)
    users = []
    for row in members[:USER_TAG_PREVIEW_LIMIT]:
        sub = subs.get(row.id)
        users.append({
            **_user_brief(row),
            "subscription_status": (
                "none" if sub is None else ("active" if now < int(sub.ends_at) else "expired")
            ),
            "reset_cards_per_period": int(sub.reset_cards_per_period or 0) if sub else None,
        })
    active = sum(1 for sub in subs.values() if now < int(sub.ends_at))
    skipped = [
        _user_brief(row) for row in members
        if row.id not in subs or not (now < int(subs[row.id].ends_at))
    ]
    return {
        "tag": normalize_user_tag(form_data.tag),
        "count": len(members),
        "subscribed_count": len(subs),
        "active_count": active,
        "users": users,
        "skipped_users": skipped[:USER_TAG_PREVIEW_LIMIT],
        "skipped_count": len(skipped),
        "truncated": len(members) > USER_TAG_PREVIEW_LIMIT,
    }


@router.post("/admin/user-tags/reset-cards")
def grant_reset_cards_by_user_tag(
    request: Request, form_data: UserTagGrantForm, admin=Depends(get_admin_user)
):
    """Add ``count`` cards to every member of a 分组 with an active subscription.

    The cards expire with each member's current period. Members without an
    active subscription are skipped and listed.
    """
    lang = _get_lang_from_request(request)
    now = _epoch_now()
    members = _tag_members(form_data.tag)
    _check_expected(form_data.expected_users, len(members), lang)
    tag = normalize_user_tag(form_data.tag)
    admin_id = getattr(admin, "id", None)
    subs = {
        row.id: UserSubscriptions.get_subscription_by_user_id(user_id=row.id) for row in members
    }
    eligible = [row for row in members if subs[row.id] and now < subs[row.id].ends_at]
    skipped = [_user_brief(row) for row in members if row not in eligible]
    for row in eligible:
        ensure_period_claimed(subs[row.id], now)
    totals = ResetCards.add([row.id for row in eligible], form_data.count)
    for row in eligible:
        _record_card_grant(
            row.id, subs[row.id], form_data.count, totals.get(row.id, 0), now,
            admin_id=admin_id, note=form_data.note, extra={"user_tag": tag},
        )
    return {
        "tag": tag,
        "count": form_data.count,
        "granted_users": len(eligible),
        "skipped_users": skipped,
        "skipped_count": len(skipped),
    }


@router.post("/admin/user-tags/reset-cards/policy")
def set_reset_card_policy_by_user_tag(
    request: Request, form_data: UserTagPolicyForm, admin=Depends(get_admin_user)
):
    """Set ``reset_cards_per_period`` on every subscription in a 分组 (next period on)."""
    lang = _get_lang_from_request(request)
    now = _epoch_now()
    members = _tag_members(form_data.tag)
    _check_expected(form_data.expected_users, len(members), lang)
    admin_id = getattr(admin, "id", None)
    tag = normalize_user_tag(form_data.tag)
    subscribed = updated = 0
    for row in members:
        sub = UserSubscriptions.get_subscription_by_user_id(user_id=row.id)
        if not sub:
            continue
        subscribed += 1
        if set_reset_card_policy(
            sub, form_data.reset_cards_per_period, now, admin_id=admin_id, note=f"分组: {tag}"
        ):
            updated += 1
    return {
        "tag": tag,
        "reset_cards_per_period": form_data.reset_cards_per_period,
        "matched_users": len(members),
        "subscribed_users": subscribed,
        "updated_users": updated,
    }


@router.get("/me", response_model=SubscriptionStatusResponse)
async def get_my_subscription_status(request: Request, user=Depends(get_verified_user)):
    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user.id)
    return _compute_status(sub, now, _get_lang_from_request(request), user_id=user.id)


@router.get("/me/events", response_model=list[SubscriptionEventModel])
async def list_my_subscription_events(
    user=Depends(get_verified_user), limit: int = 50, offset: int = 0
):
    return SubscriptionEvents.list_events_by_user_id(user.id, limit=limit, offset=offset)


############################
# Reset cards
############################


@router.post("/me/reset-card/use", response_model=SubscriptionStatusResponse)
def use_my_reset_card(request: Request, user=Depends(get_verified_user)):
    """Spend one reset card: balance -> full current-period quota.

    Only the amount changes. Anchor, period start, next reset and
    ``balance_reset_last_at`` stay as they are, so the scheduled automatic
    reset still happens on time.
    """
    lang = _get_lang_from_request(request)
    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user.id)
    if not sub or not (now < sub.ends_at):
        raise HTTPException(
            status_code=400,
            detail=_t(lang, "订阅未生效，无法使用重置卡。", "Subscription is not active."),
        )
    info = get_balance_reset_info(sub, now)
    quota = Decimal((info or {}).get("reset_credit") or 0)
    period_start_at = int((info or {}).get("period_start_at") or 0)
    if not info or quota <= 0 or period_start_at <= 0:
        raise HTTPException(
            status_code=400,
            detail=_t(lang, "本期额度未配置。", "Balance reset policy is not configured."),
        )
    last_reset_at = sub.balance_reset_last_at
    if period_start_at <= now and (last_reset_at is None or int(last_reset_at) < period_start_at):
        # The scheduled reset for this period is about to run and would
        # overwrite the restore; let it land first so the card is not wasted.
        raise HTTPException(
            status_code=409,
            detail=_t(
                lang,
                "本期自动更新正在进行，请稍后再试。",
                "This period's automatic update is in progress, please retry shortly.",
            ),
        )

    result = ResetCards.use_card(
        user_id=user.id,
        quota=quota,
        detail=SetCreditFormDetail(
            api_path="",
            api_params={
                "reason": "subscription_reset_card",
                "plan": sub.plan,
                "reset_credit": str(quota),
                "period_start_at": period_start_at,
                "next_reset_at": info.get("next_reset_at"),
            },
            desc="subscription: reset card",
        ),
    )
    status = result.get("status")
    if status == "no_card":
        raise HTTPException(
            status_code=400, detail=_t(lang, "没有可用的重置卡。", "No reset card available.")
        )
    if status == "full":
        raise HTTPException(
            status_code=400,
            detail=_t(lang, "余额已是本期满额，无需重置。", "Balance is already at the full quota."),
        )
    if status != "ok":
        raise HTTPException(status_code=500, detail="reset card failed")

    SubscriptionEvents.create_event(
        user_id=user.id,
        admin_id=None,
        action="reset_card_used",
        old={"credit": str(result["credit_before"]), "reset_cards": result["reset_cards_before"]},
        new={
            "credit": str(result["credit"]),
            "reset_cards": result["reset_cards"],
            "expires_at": reset_cards_expire_at(sub, info),
            "plan": sub.plan,
            "period_start_at": period_start_at,
            "next_reset_at": info.get("next_reset_at"),
        },
        note=None,
    )
    updated = UserSubscriptions.get_subscription_by_user_id(user_id=user.id) or sub
    return _compute_status(updated, _epoch_now(), lang, user_id=user.id)


def _allowed_model_ids(request: Request, user) -> Optional[list[str]]:
    """Model ids the user may call, or None when the catalog is unavailable."""
    try:
        from open_webui.routers.dsh_web import _authorized_model_catalog

        return list(_authorized_model_catalog(request, user).keys())
    except Exception:
        return None


def _usage_response(request: Request, target_user, basis: str = "subscription") -> dict:
    from open_webui.utils.subscription_usage import build_usage_report

    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=target_user.id)
    credit = Credits.get_credit_by_user_id(user_id=target_user.id)
    balance = Decimal(credit.credit) if credit and credit.credit is not None else Decimal("0")
    if sub and sub.ends_at <= now:
        balance = Decimal("0")
    return build_usage_report(
        user_id=target_user.id,
        subscription=sub,
        balance=balance,
        reset_cards=_reset_card_summary(target_user.id, sub, now)["count"],
        now=now,
        lang=_get_lang_from_request(request),
        allowed_model_ids=_allowed_model_ids(request, target_user),
        basis=basis,
    )


@router.get("/me/usage")
def get_my_subscription_usage(request: Request, basis: Literal["subscription", "calendar_month"] = "subscription", user=Depends(get_verified_user)):
    return _usage_response(request, user, basis)


@router.get("/{user_id}", response_model=SubscriptionStatusResponse)
async def get_user_subscription_status(
    request: Request, user_id: str, _=Depends(get_admin_user)
):
    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    return _compute_status(sub, now, _get_lang_from_request(request), user_id=user_id)


@router.get("/{user_id}/usage")
def get_user_subscription_usage(request: Request, user_id: str, _=Depends(get_admin_user)):
    user = Users.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)
    return _usage_response(request, user)


class GrantResetCardsForm(BaseModel):
    count: int = Field(ge=1, le=MAX_RESET_CARD_GRANT)
    note: Optional[str] = Field(default=None, max_length=500)


def _record_card_grant(
    user_id: str,
    sub: UserSubscriptionModel,
    count: int,
    total: int,
    now: int,
    *,
    admin_id: Optional[str],
    note: Optional[str],
    extra: Optional[dict] = None,
) -> None:
    SubscriptionEvents.create_event(
        user_id=user_id,
        admin_id=admin_id,
        action="reset_cards_granted",
        old={"reset_cards": int(total) - int(count)},
        new={
            "reset_cards": int(total),
            "count": int(count),
            "source": "manual",
            "expires_at": reset_cards_expire_at(sub, get_balance_reset_info(sub, now)),
            **(extra or {}),
        },
        note=note or None,
    )


@router.post("/{user_id}/reset-cards", response_model=SubscriptionStatusResponse)
def grant_user_reset_cards(
    request: Request,
    user_id: str,
    form_data: GrantResetCardsForm,
    admin=Depends(get_admin_user),
):
    """Add cards that expire with the user's current period. Balance and cycle unchanged."""
    if not Users.get_user_by_id(user_id):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)
    lang = _get_lang_from_request(request)
    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    if not sub or not (now < sub.ends_at):
        raise HTTPException(
            status_code=400,
            detail=_t(
                lang,
                "该用户没有有效订阅，重置卡只能在有效的订阅周期内发放。",
                "The user has no active subscription; reset cards live inside an active period.",
            ),
        )
    ensure_period_claimed(sub, now)
    totals = ResetCards.add([user_id], form_data.count)
    _record_card_grant(
        user_id, sub, form_data.count, totals.get(user_id, 0), now,
        admin_id=getattr(admin, "id", None), note=form_data.note,
    )
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub
    return _compute_status(sub, _epoch_now(), lang, user_id=user_id)


class SetResetCardsForm(BaseModel):
    count: int = Field(ge=0, le=MAX_RESET_CARD_GRANT)


@router.post("/{user_id}/reset-cards/set", response_model=SubscriptionStatusResponse)
def set_user_reset_cards(
    request: Request,
    user_id: str,
    form_data: SetResetCardsForm,
    admin=Depends(get_admin_user),
):
    if not Users.get_user_by_id(user_id):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)
    now = _epoch_now()
    lang = _get_lang_from_request(request)
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    if not sub or sub.ends_at <= now:
        raise HTTPException(status_code=400, detail=_t(
            lang, "该用户没有有效订阅。", "The user has no active subscription.",
        ))
    ensure_period_claimed(sub, now)
    if not ResetCards.set_count(user_id, form_data.count, admin_id=getattr(admin, "id", None), now=_epoch_now()):
        raise HTTPException(status_code=409, detail=_t(
            lang, "订阅状态已变更，请刷新后重试。", "The subscription has changed. Refresh and try again.",
        ))
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    return _compute_status(sub, _epoch_now(), lang, user_id=user_id)


class ResetCardPolicyForm(BaseModel):
    reset_cards_per_period: int = Field(ge=0, le=MAX_RESET_CARDS_PER_PERIOD)


@router.post("/{user_id}/reset-cards/policy", response_model=SubscriptionStatusResponse)
def update_user_reset_card_policy(
    request: Request,
    user_id: str,
    form_data: ResetCardPolicyForm,
    admin=Depends(get_admin_user),
):
    """Change the per-period grant; it takes effect at the next period start."""
    if not Users.get_user_by_id(user_id):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)
    lang = _get_lang_from_request(request)
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    if not sub:
        raise HTTPException(status_code=400, detail="subscription not found")
    if set_reset_card_policy(
        sub, form_data.reset_cards_per_period, _epoch_now(), admin_id=getattr(admin, "id", None)
    ):
        sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub
    return _compute_status(sub, _epoch_now(), lang, user_id=user_id)


@router.post("/{user_id}", response_model=SubscriptionStatusResponse)
async def upsert_subscription(
    request: Request,
    user_id: str,
    form_data: UpsertSubscriptionForm,
    admin=Depends(get_admin_user),
):
    user = Users.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)

    now = _epoch_now()
    existing = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    existing_dump = _dump_model(existing)

    ends_at = int(form_data.ends_at)
    if ends_at <= now:
        raise HTTPException(status_code=400, detail="ends_at must be in the future")

    plan = (form_data.plan or "subscription").strip() or "subscription"
    plan_l = plan.lower()
    timezone_value = "Asia/Shanghai"

    existing_plan_l = ((existing.plan if existing else "") or "").strip().lower()
    plan_changed = existing_plan_l and existing_plan_l != plan_l

    if existing and existing.ends_at > now and not plan_changed:
        starts_at = int(existing.starts_at)
    else:
        starts_at = now

    existing_anchor_at = 0
    if existing:
        try:
            existing_anchor_at = int(getattr(existing, "balance_reset_anchor_at", 0) or 0)
        except Exception:
            existing_anchor_at = 0
        if existing_anchor_at <= 0:
            existing_anchor_at = _next_6am_epoch(
                int(getattr(existing, "starts_at", 0) or 0), timezone_value
            )

    should_reset_anchor = (
        plan_changed
        or not existing_anchor_at
        or (existing is not None and existing.ends_at <= now)
    )

    if should_reset_anchor:
        balance_reset_anchor_at = int(_next_6am_epoch(int(starts_at), timezone_value))
    else:
        balance_reset_anchor_at = int(existing_anchor_at)

    balance_reset_interval_days = get_default_reset_interval_for_plan(plan)
    reset_credit = (
        form_data.balance_reset_credit
        if form_data.balance_reset_credit is not None and form_data.balance_reset_credit > 0
        else get_default_reset_credit_for_plan(plan)
    )

    is_new_or_renewal = (existing is None) or (existing.ends_at <= now) or plan_changed
    preserve_last_at = None
    if not is_new_or_renewal and existing:
        preserve_last_at = getattr(existing, "balance_reset_last_at", None)

    sub = UserSubscriptions.upsert_subscription(
        user_id=user_id,
        plan=plan,
        starts_at=starts_at,
        ends_at=ends_at,
        timezone=timezone_value,
        balance_reset_interval_days=balance_reset_interval_days,
        balance_reset_anchor_at=balance_reset_anchor_at,
        balance_reset_credit=reset_credit,
        balance_reset_last_at=None if is_new_or_renewal else preserve_last_at,
        balance_reset_time_of_day=None,
        balance_reset_mode="reset_to",
        note=form_data.note,
        reset_cards_per_period=form_data.reset_cards_per_period,
    )

    if is_new_or_renewal:
        _maybe_apply_subscription_initial_balance(
            user_id=user_id,
            sub=sub,
            now=_epoch_now(),
            reason="subscription_applied",
        )
    _apply_reset_card_policy(
        user_id, existing, _epoch_now(),
        new_period=is_new_or_renewal, admin_id=getattr(admin, "id", None),
    )
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub

    SubscriptionEvents.create_event(
        user_id=user_id,
        admin_id=getattr(admin, "id", None),
        action=("created" if existing is None else ("renewed" if existing.ends_at <= now else "updated")),
        old=existing_dump,
        new=_dump_model(sub),
        note=(form_data.note or None),
    )
    return _compute_status(sub, _epoch_now(), _get_lang_from_request(request))


############################
# Set end date (re-anchor the schedule backward from the end)
############################


class EndDatePreviewForm(BaseModel):
    ends_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    plan: Optional[str] = None


def _end_date_plan(existing: Optional[UserSubscriptionModel], plan: Optional[str], now: int) -> str:
    """The plan an end-date edit keeps; without an active subscription it creates a paid one."""
    if plan and plan.strip():
        return plan.strip()
    if existing and now < existing.ends_at and existing.plan:
        return existing.plan
    return "subscription"


def _end_date_plan_schedule(
    existing: Optional[UserSubscriptionModel], ends_on: str, plan: str, now: int, lang: str
) -> dict:
    timezone_value = (existing.timezone if existing else None) or "Asia/Shanghai"
    try:
        if ends_on > MAX_SUBSCRIPTION_END_DATE:
            raise ValueError
        ends_at = end_date_to_epoch(ends_on, timezone_value)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=_t(
                lang,
                f"到期日无效（最晚 {MAX_SUBSCRIPTION_END_DATE}）。",
                f"Invalid end date (latest {MAX_SUBSCRIPTION_END_DATE}).",
            ),
        )
    if ends_at <= now:
        raise HTTPException(
            status_code=400,
            detail=_t(lang, "到期日必须晚于现在。", "The end date must be after now."),
        )
    active = bool(existing and now < existing.ends_at)
    plan_changed = bool(
        active and (existing.plan or "").strip().lower() != plan.strip().lower()
    )
    if active and not plan_changed and existing.balance_reset_interval_days:
        interval_days = int(existing.balance_reset_interval_days)
    else:
        interval_days = get_default_reset_interval_for_plan(plan)
    schedule = compute_end_date_schedule(ends_at, now, interval_days)
    return {
        **schedule,
        "timezone": timezone_value,
        "plan": plan,
        "creates_period": (not active) or plan_changed,
        "days_from_now": _ceil_div(ends_at - now, SECONDS_PER_DAY),
        "period_days_left": _ceil_div(schedule["period_end_at"] - now, SECONDS_PER_DAY),
    }


@router.post("/{user_id}/end-date/preview")
def preview_subscription_end_date(
    request: Request, user_id: str, form_data: EndDatePreviewForm, _=Depends(get_admin_user)
):
    """What setting the end date would do; nothing is written."""
    if not Users.get_user_by_id(user_id):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)
    now = _epoch_now()
    existing = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    plan = _end_date_plan(existing, form_data.plan, now)
    schedule = _end_date_plan_schedule(
        existing, form_data.ends_on, plan, now, _get_lang_from_request(request)
    )
    return {**schedule, "now": now, "ends_on": form_data.ends_on}


def _schedule_snapshot(sub: Optional[UserSubscriptionModel], now: int) -> Optional[dict]:
    if not sub:
        return None
    info = get_balance_reset_info(sub, now) if now < sub.ends_at else None
    return {
        "ends_at": int(sub.ends_at),
        "anchor_at": int(sub.balance_reset_anchor_at or 0) or None,
        "next_reset_at": (info or {}).get("next_reset_at"),
        "plan": sub.plan,
    }


def _extend_to_end_date(
    request: Request, user_id: str, form_data: "ExtendSubscriptionForm", admin
) -> dict:
    """Set ``ends_at`` to ``ends_on`` 06:00 and re-anchor the reset schedule.

    For an active subscription with the same plan this is one UPDATE: the
    end, the anchor (latest boundary at or before now) and both claim
    markers, so the edit causes neither a balance reset nor a card grant;
    the balance and the cards are not touched. Without an active
    subscription (or on a plan change) a new period starts the same way a
    custom-days extend starts one, on the re-anchored boundaries.
    """
    lang = _get_lang_from_request(request)
    now = _epoch_now()
    admin_id = getattr(admin, "id", None)
    existing = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    plan = _end_date_plan(existing, form_data.plan, now)
    schedule = _end_date_plan_schedule(existing, form_data.ends_on, plan, now, lang)
    old = _schedule_snapshot(existing, now)

    reset_credit = (
        form_data.balance_reset_credit
        if form_data.balance_reset_credit is not None and form_data.balance_reset_credit > 0
        else None
    )
    if not schedule["creates_period"]:
        sub = UserSubscriptions.set_end_date(
            user_id,
            ends_at=schedule["ends_at"],
            anchor_at=schedule["anchor_at"],
            period_start_at=schedule["period_start_at"],
            now=now,
            balance_reset_credit=reset_credit,
        )
        if sub is None:
            raise HTTPException(
                status_code=409,
                detail=_t(lang, "订阅状态已变化，请刷新后重试。", "The subscription changed; reload and retry."),
            )
    else:
        sub = UserSubscriptions.upsert_subscription(
            user_id=user_id,
            plan=plan,
            starts_at=now,
            ends_at=schedule["ends_at"],
            timezone=schedule["timezone"],
            balance_reset_interval_days=schedule["interval_days"],
            balance_reset_anchor_at=schedule["anchor_at"],
            balance_reset_credit=reset_credit or get_default_reset_credit_for_plan(plan),
            balance_reset_last_at=None,
            balance_reset_time_of_day=None,
            balance_reset_mode="reset_to",
            note=form_data.note if form_data.note is not None else (existing.note if existing else None),
            reset_cards_per_period=form_data.reset_cards_per_period,
        )
        _maybe_apply_subscription_initial_balance(
            user_id=user_id, sub=sub, now=now, reason="subscription_applied"
        )
        _apply_reset_card_policy(user_id, existing, now, new_period=True, admin_id=admin_id)

    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub
    if form_data.reset_cards_per_period is not None and sub and not schedule["creates_period"]:
        # Same rule as the policy endpoint: the new count applies from the next period.
        set_reset_card_policy(sub, form_data.reset_cards_per_period, now, admin_id=admin_id)
        sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub

    SubscriptionEvents.create_event(
        user_id=user_id,
        admin_id=admin_id,
        action="end_date_set",
        old=old,
        new={
            **(_schedule_snapshot(sub, now) or {}),
            "ends_on": form_data.ends_on,
            "period_start_at": schedule["period_start_at"],
            "created_period": schedule["creates_period"],
        },
        note=(form_data.note or None),
    )
    return _compute_status(sub, _epoch_now(), lang, user_id=user_id)


@router.post("/{user_id}/extend", response_model=SubscriptionStatusResponse)
async def extend_subscription(
    request: Request,
    user_id: str,
    form_data: ExtendSubscriptionForm,
    admin=Depends(get_admin_user),
):
    user = Users.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)

    if form_data.ends_on is not None:
        return _extend_to_end_date(request, user_id, form_data, admin)

    now = _epoch_now()
    existing = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    existing_dump = _dump_model(existing)
    is_renewal = (not existing) or (existing.ends_at <= now)

    plan = (form_data.plan or (existing.plan if existing else "subscription")).strip() or "subscription"
    plan_l = plan.lower()

    existing_plan_l = ((existing.plan if existing else "") or "").strip().lower()
    plan_changed = existing_plan_l and existing_plan_l != plan_l

    added_days = 0
    if form_data.months:
        added_days += int(form_data.months) * 30
    if form_data.days:
        added_days += int(form_data.days)
    if added_days <= 0:
        raise HTTPException(status_code=400, detail="months or days must be specified")

    upgrade_mode = (form_data.upgrade_mode or "").strip().lower()
    if upgrade_mode not in {"accumulate", "reset"}:
        upgrade_mode = "accumulate"

    timezone_value = "Asia/Shanghai"
    base = _next_6am_epoch(now, timezone_value)

    remaining_days = 0
    if upgrade_mode == "accumulate" and existing and existing.ends_at > now:
        remaining_seconds = max(0, int(existing.ends_at) - int(base))
        remaining_days = _ceil_div(remaining_seconds, SECONDS_PER_DAY)

    total_days = added_days + remaining_days if upgrade_mode == "accumulate" else added_days

    ends_at = base + int(total_days) * SECONDS_PER_DAY

    force_last_at = None

    if is_renewal or upgrade_mode == "reset":
        starts_at = now
        balance_reset_anchor_at = _next_6am_epoch(now, timezone_value)
    elif existing and existing.ends_at > now and not plan_changed:
        starts_at = int(existing.starts_at)
        existing_anchor_at = int(getattr(existing, "balance_reset_anchor_at", 0) or 0)
        if existing_anchor_at <= 0:
            existing_anchor_at = _next_6am_epoch(int(existing.starts_at), timezone_value)
        balance_reset_anchor_at = existing_anchor_at
    elif existing and existing.ends_at > now and plan_changed:
        starts_at = now
        if existing_plan_l == "trial":
            remaining_trial_seconds = max(0, int(existing.ends_at) - now)
            remaining_trial_days_for_anchor = _ceil_div(remaining_trial_seconds, SECONDS_PER_DAY)
            balance_reset_anchor_at = (
                _next_6am_epoch(now, timezone_value)
                + remaining_trial_days_for_anchor * SECONDS_PER_DAY
            )
            force_last_at = balance_reset_anchor_at
        else:
            balance_reset_anchor_at = _next_6am_epoch(now, timezone_value)
    else:
        starts_at = now
        balance_reset_anchor_at = _next_6am_epoch(now, timezone_value)

    balance_reset_interval_days = get_default_reset_interval_for_plan(plan)

    if plan_changed:
        balance_reset_credit = get_default_reset_credit_for_plan(plan)
    else:
        balance_reset_credit = (
            form_data.balance_reset_credit
            if form_data.balance_reset_credit is not None and form_data.balance_reset_credit > 0
            else get_default_reset_credit_for_plan(plan)
        )

    note = form_data.note if form_data.note is not None else (existing.note if existing else None)

    should_grant_balance = is_renewal or plan_changed or upgrade_mode == "reset"

    preserve_last_at = None
    if not should_grant_balance and existing:
        preserve_last_at = getattr(existing, "balance_reset_last_at", None)

    if force_last_at is not None:
        upsert_last_at = force_last_at
    elif should_grant_balance:
        upsert_last_at = None
    else:
        upsert_last_at = preserve_last_at

    sub = UserSubscriptions.upsert_subscription(
        user_id=user_id,
        plan=plan,
        starts_at=starts_at,
        ends_at=ends_at,
        timezone=timezone_value,
        balance_reset_interval_days=balance_reset_interval_days,
        balance_reset_anchor_at=balance_reset_anchor_at,
        balance_reset_credit=balance_reset_credit,
        balance_reset_last_at=upsert_last_at,
        balance_reset_time_of_day=None,
        balance_reset_mode="reset_to",
        note=note,
        reset_cards_per_period=form_data.reset_cards_per_period,
    )

    if should_grant_balance:
        _maybe_apply_subscription_initial_balance(
            user_id=user_id,
            sub=sub,
            now=_epoch_now(),
            reason="subscription_applied",
        )
    _apply_reset_card_policy(
        user_id, existing, _epoch_now(),
        new_period=bool(should_grant_balance), admin_id=getattr(admin, "id", None),
    )
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub

    SubscriptionEvents.create_event(
        user_id=user_id,
        admin_id=getattr(admin, "id", None),
        action=("created" if existing is None else ("renewed" if is_renewal else "extended")),
        old=existing_dump,
        new=_dump_model(sub),
        note=(form_data.note or None),
    )
    return _compute_status(sub, _epoch_now(), _get_lang_from_request(request))


@router.get("/{user_id}/events", response_model=list[SubscriptionEventModel])
async def list_user_subscription_events(
    user_id: str, limit: int = 50, offset: int = 0, _=Depends(get_admin_user)
):
    return SubscriptionEvents.list_events_by_user_id(user_id, limit=limit, offset=offset)

@router.post("/{user_id}/balance/reset", response_model=SubscriptionStatusResponse)
async def reset_subscription_balance(
    request: Request, user_id: str, admin=Depends(get_admin_user)
):
    user = Users.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)

    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    if not sub:
        raise HTTPException(status_code=400, detail="subscription not found")

    if not (now < sub.ends_at):
        raise HTTPException(status_code=400, detail="subscription is not active")

    balance_info = get_balance_reset_info(sub, now)
    if not balance_info:
        raise HTTPException(status_code=400, detail="balance reset policy is not configured")

    reset_credit = balance_info.get("reset_credit")
    period_start_at = int(balance_info.get("period_start_at") or 0)
    if period_start_at <= 0 or reset_credit is None or reset_credit <= 0:
        raise HTTPException(status_code=400, detail="balance reset policy is not configured")

    new_credit = Decimal(reset_credit)

    Credits.set_credit_by_user_id(
        SetCreditForm(
            user_id=user_id,
            credit=new_credit,
            detail=SetCreditFormDetail(
                api_path="",
                api_params={
                    "reason": "subscription_balance_reset_manual",
                    "plan": sub.plan,
                    "kind": balance_info.get("kind"),
                    "interval_days": balance_info.get("interval_days"),
                    "interval_months": balance_info.get("interval_months"),
                    "time_of_day_seconds": balance_info.get("time_of_day_seconds"),
                    "reset_credit": str(reset_credit),
                    "mode": "reset_to",
                    "period_start_at": period_start_at,
                },
                desc="subscription manual balance reset",
            ),
        )
    )
    # Amount only: the marker may advance to the current period (the reset
    # already covers it) but never moves back, so anchor, period and the next
    # automatic reset are unchanged.
    UserSubscriptions.update_balance_reset_last_at_if_older(
        user_id=user_id, new_at=period_start_at, must_be_older_than=period_start_at
    )
    SubscriptionEvents.create_event(
        user_id=user_id,
        admin_id=getattr(admin, "id", None),
        action="balance_reset_manual",
        old=_dump_model(sub),
        new=_dump_model(UserSubscriptions.get_subscription_by_user_id(user_id=user_id)),
        note=None,
    )

    updated = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    return _compute_status(updated, _epoch_now(), _get_lang_from_request(request))


@router.post("/{user_id}/expire", response_model=SubscriptionStatusResponse)
async def expire_user_subscription(request: Request, user_id: str, admin=Depends(get_admin_user)):
    user = Users.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.USER_NOT_FOUND)

    now = _epoch_now()
    existing = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    existing_dump = _dump_model(existing)

    sub = UserSubscriptions.expire_subscription(user_id=user_id, ends_at=now)

    credit_now = Credits.init_credit_by_user_id(user_id=user_id)
    if credit_now and credit_now.credit is not None and credit_now.credit != 0:
        Credits.set_credit_by_user_id(
            SetCreditForm(
                user_id=user_id,
                credit=Decimal("0"),
                detail=SetCreditFormDetail(
                    api_path="",
                    api_params={"reason": "subscription_expired_admin"},
                    desc="subscription expired: clear credit (admin)",
                ),
            )
        )
    UserSubscriptions.mark_credit_cleared(user_id=user_id, at=now)
    # Cards end with the subscription; release the period claim so a renewal
    # inside the same period sets the counter again.
    ResetCards.clear(user_id)
    UserSubscriptions.clear_reset_cards_claim(user_id)
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id) or sub
    SubscriptionEvents.create_event(
        user_id=user_id,
        admin_id=getattr(admin, "id", None),
        action="expired_admin",
        old=existing_dump,
        new=_dump_model(sub),
        note=None,
    )
    return _compute_status(sub, now, _get_lang_from_request(request))
