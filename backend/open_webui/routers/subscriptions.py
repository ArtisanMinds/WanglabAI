import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from open_webui.constants import ERROR_MESSAGES
from open_webui.models.credits import Credits, SetCreditForm, SetCreditFormDetail
from open_webui.models.subscriptions import (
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
from open_webui.utils.subscription_schedule import (
    DEFAULT_SUBSCRIPTION_RESET_CREDIT,
    DEFAULT_TRIAL_RESET_CREDIT,
    DEFAULT_SUBSCRIPTION_RESET_INTERVAL_DAYS,
    DEFAULT_TRIAL_RESET_INTERVAL_DAYS,
    DEFAULT_TRIAL_DAYS,
    get_balance_reset_info,
    get_default_reset_credit_for_plan,
    get_default_reset_interval_for_plan,
)
import sqlalchemy as sa


router = APIRouter()
PAGE_ITEM_COUNT = 30
SECONDS_PER_DAY = 86400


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


def _compute_status(
    sub: Optional[UserSubscriptionModel], now: int, lang: str
) -> dict:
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


class UpsertSubscriptionForm(BaseModel):
    plan: str = Field(default="custom")
    starts_at: Optional[int] = Field(default=None, gt=0)
    ends_at: int = Field(gt=0)
    timezone: str = Field(default="Asia/Shanghai")
    balance_reset_interval_days: Optional[int] = Field(default=None, ge=0)
    balance_reset_credit: Optional[Decimal] = Field(default=None, ge=0)
    balance_reset_mode: Optional[str] = Field(default="reset_to")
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
    note: Optional[str] = None

    @model_validator(mode="after")
    def _validate_duration(self):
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
async def list_all_subscription_events(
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
async def get_subscription_statistics(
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
    uid_filter = lambda q: q.filter(UserSubscription.user_id.in_(user_ids)) if user_ids else q

    with get_db() as db:
        user_q = db.query(UserTable)
        if user_ids:
            user_q = user_q.filter(UserTable.id.in_(user_ids))
        total_users = int(user_q.count() or 0)

        sub_q = db.query(UserSubscription)
        if user_ids:
            sub_q = sub_q.filter(UserSubscription.user_id.in_(user_ids))
        total_subs = int(sub_q.count() or 0)

        active_count = int(
            uid_filter(
                db.query(UserSubscription)
                .filter(UserSubscription.ends_at > now)
                .filter(sa.func.lower(UserSubscription.plan) != "trial")
            ).count()
            or 0
        )
        trial_count = int(
            uid_filter(
                db.query(UserSubscription)
                .filter(UserSubscription.ends_at > now)
                .filter(sa.func.lower(UserSubscription.plan) == "trial")
            ).count()
            or 0
        )
        pending_count = 0
        expired_count = int(
            uid_filter(
                db.query(UserSubscription)
                .filter(UserSubscription.ends_at <= now)
            ).count()
            or 0
        )
        none_count = max(0, total_users - total_subs)

        soon_expire_7d_count = int(
            uid_filter(
                db.query(UserSubscription)
                .filter(UserSubscription.ends_at > now, UserSubscription.ends_at <= soon_expire_7d)
            ).count()
            or 0
        )
        soon_expire_15d_count = int(
            uid_filter(
                db.query(UserSubscription)
                .filter(UserSubscription.ends_at > now, UserSubscription.ends_at <= soon_expire_15d)
            ).count()
            or 0
        )

        plan_rows = (
            uid_filter(
                db.query(UserSubscription.plan, sa.func.count(UserSubscription.id))
                .filter(UserSubscription.ends_at > now)
            )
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
            "active": active_count,
            "trial": trial_count,
            "pending": pending_count,
            "expired": expired_count,
            "none": none_count,
        },
        "active_plan_pie": active_plan_pie,
        "soon_expire_7d_count": soon_expire_7d_count,
        "soon_expire_15d_count": soon_expire_15d_count,
    }


@router.get("/me", response_model=SubscriptionStatusResponse)
async def get_my_subscription_status(request: Request, user=Depends(get_verified_user)):
    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user.id)
    return _compute_status(sub, now, _get_lang_from_request(request))


@router.get("/me/events", response_model=list[SubscriptionEventModel])
async def list_my_subscription_events(
    user=Depends(get_verified_user), limit: int = 50, offset: int = 0
):
    return SubscriptionEvents.list_events_by_user_id(user.id, limit=limit, offset=offset)


@router.get("/{user_id}", response_model=SubscriptionStatusResponse)
async def get_user_subscription_status(
    request: Request, user_id: str, _=Depends(get_admin_user)
):
    now = _epoch_now()
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    return _compute_status(sub, now, _get_lang_from_request(request))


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
    )

    if is_new_or_renewal:
        _maybe_apply_subscription_initial_balance(
            user_id=user_id,
            sub=sub,
            now=_epoch_now(),
            reason="subscription_applied",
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
    )

    if should_grant_balance:
        _maybe_apply_subscription_initial_balance(
            user_id=user_id,
            sub=sub,
            now=_epoch_now(),
            reason="subscription_applied",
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
    UserSubscriptions.update_balance_reset_last_at(user_id=user_id, at=period_start_at)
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
