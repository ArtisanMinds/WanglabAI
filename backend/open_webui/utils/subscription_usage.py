"""Per-cycle usage aggregation and rule-based suggestions.

The usage source is the settled billing ledger (``billing_records``), the same
receipts the admin statistics page reads. Bounds come from the subscription
schedule; without an active subscription the calendar month is used.
Suggestions are deterministic rules; no model is called.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, case, cast, func, or_, select

from open_webui.internal.db import get_db
from open_webui.models.credits import CreditLog, billing_records
from open_webui.utils.subscription_schedule import (
    DEFAULT_SUBSCRIPTION_TIMEZONE,
    get_balance_reset_info,
)

DAY = 86400
MAX_PERIOD_DAYS = 400
MAX_MODELS = 12
MAX_SUGGESTIONS = 5

TOP_MODEL_SHARE = Decimal("0.6")
TOP_MODEL_MIN_REQUESTS = 5
ALTERNATIVE_MIN_REQUESTS = 3
ALTERNATIVE_MAX_RATIO = Decimal("0.34")
PACE_CHANGE_RATIO = Decimal("0.3")
LOW_BALANCE_RATIO = Decimal("0.2")


def _tz(name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_SUBSCRIPTION_TIMEZONE)
    except Exception:
        return ZoneInfo(DEFAULT_SUBSCRIPTION_TIMEZONE)


def _local(epoch: int, tz_name: str) -> datetime:
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).astimezone(_tz(tz_name))


def _epoch(dt: datetime) -> int:
    return int(dt.astimezone(timezone.utc).timestamp())


def _month_start(dt: datetime) -> datetime:
    return dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month(dt: datetime) -> datetime:
    return (dt.replace(day=28) + timedelta(days=4)).replace(day=1)


def compute_usage_windows(subscription, now: int, basis: str = "subscription") -> dict[str, Any]:
    """Return the current and previous usage windows.

    For an active subscription the current window is the balance period that
    contains ``now``. Before the first scheduled reset (the anchor lies in the
    future) the window starts when the subscription started, since the first
    quota was applied then.
    """
    now = int(now)
    info = None
    if basis != "calendar_month" and subscription is not None and now < int(subscription.ends_at or 0):
        info = get_balance_reset_info(subscription, now)

    if info:
        tz_name = info.get("timezone") or DEFAULT_SUBSCRIPTION_TIMEZONE
        interval = max(1, min(int(info.get("interval_days") or 1), MAX_PERIOD_DAYS)) * DAY
        period_start = int(info["period_start_at"])
        period_end = int(info.get("next_reset_at_raw") or period_start + interval)
        if period_start > now:
            current_start = max(int(subscription.starts_at or now), period_end - 2 * interval)
            current_start = min(current_start, now)
        else:
            current_start = period_start
        return {
            "basis": "subscription",
            "timezone": tz_name,
            "interval_days": interval // DAY,
            "current": (current_start, period_end),
            "previous": (current_start - interval, current_start),
            "next_reset_at": info.get("next_reset_at"),
        }

    tz_name = getattr(subscription, "timezone", None) or DEFAULT_SUBSCRIPTION_TIMEZONE
    start = _month_start(_local(now, tz_name))
    previous_start = _month_start(start - timedelta(days=1))
    return {
        "basis": "calendar_month",
        "timezone": tz_name,
        "interval_days": None,
        "current": (_epoch(start), _epoch(_next_month(start))),
        "previous": (_epoch(previous_start), _epoch(start)),
        "next_reset_at": None,
    }


def calendar_buckets(window: tuple[int, int], tz_name: str) -> list[tuple[int, int]]:
    """Clip local calendar days to the billing window, including DST changes."""
    start, end = window
    buckets = []
    while start < end:
        midnight = _local(start, tz_name).replace(hour=0, minute=0, second=0, microsecond=0)
        boundary = min(end, _epoch(midnight + timedelta(days=1)))
        buckets.append((start, boundary))
        start = boundary
    return buckets


def query_usage_rows(
    user_id: Optional[str], start: int, end: int, *, buckets=None,
    user_ids: Optional[list[str]] = None, by_user: bool = False, db=None,
) -> tuple[list[dict], dict[str, str], dict]:
    """Aggregate settled charges by day offset (from ``start``) and model."""
    from open_webui.utils.conversation_analytics import analytics_model_catalog

    with get_db() if db is None else nullcontext(db) as db:
        aliases, presentation = analytics_model_catalog(db)
        records = billing_records(
            start_time=int(start), end_time=int(end),
            user_ids=[user_id] if user_id is not None else user_ids, model_aliases=aliases,
        )
        # Integer division; offsets are non-negative so truncation == floor.
        day_index = (
            case(*[(records.c.created_at < upper, index) for index, (_, upper) in enumerate(buckets)], else_=-1)
            if buckets else (records.c.created_at - int(start)) // DAY
        )
        receipt_usage = CreditLog.summary["usage"]
        image_count = cast(receipt_usage["image_count"].as_string(), BigInteger)
        image_route = receipt_usage["wanglab_credit_api_path"].as_string() == "/api/v1/agents/relay/images"
        from open_webui.models.models import Model
        image_ids = [aliases.get(row.id, row.id) for row in db.execute(select(Model.id, Model.meta))
                     if ((row.meta or {}).get("capabilities") or {}).get("is_image_model") is True]
        is_image = or_(
            image_route, records.c.model_id.in_(image_ids),
            image_count.isnot(None),
            records.c.model_id.like("%gpt-image-%"), records.c.model_id.like("%nano-banana-%"),
        )
        unknown_images = case((image_count.is_(None) & is_image, 1), else_=0)
        # Classify from receipt metadata and historical IDs, before catalog
        # aliases can turn a tool ID into an ordinary display-model ID.
        receipt_model = CreditLog.summary["api_params"]["model"]["id"].as_string()
        receipt_tool = receipt_usage["web_tool_billing"]["tool"].as_string()
        tool_id = case(
            (or_(receipt_tool == "search", receipt_model.in_(["web_search", "deepseek-search"])), "web_search"),
            (or_(receipt_tool == "fetch", receipt_model.in_(["web_fetch", "deepseek-fetch"])), "web_fetch"),
            (receipt_model == "web_research", "web_research"),
            (is_image, "image"),
            else_=None,
        )
        token_request = (records.c.total_tokens > 0) & tool_id.is_(None)
        rows = db.execute(
            select(
                day_index.label("day"),
                *([records.c.user_id] if by_user else []),
                records.c.model_id,
                tool_id.label("tool_id"),
                func.max(records.c.model_name).label("model_name"),
                func.count().label("requests"),
                func.sum(case((token_request, 1), else_=0)).label("token_requests"),
                func.sum(case((token_request, records.c.total_tokens), else_=0)).label("token_request_tokens"),
                func.coalesce(func.sum(records.c.total_cost), 0).label("cost"),
                func.coalesce(func.sum(records.c.total_tokens), 0).label("tokens"),
                func.coalesce(func.sum(records.c.input_tokens), 0).label("input_tokens"),
                func.coalesce(func.sum(records.c.uncached_input_tokens), 0).label("uncached_input_tokens"),
                func.coalesce(func.sum(records.c.cache_read_tokens), 0).label("cache_read_tokens"),
                func.coalesce(func.sum(records.c.cache_write_tokens), 0).label("cache_write_tokens"),
                func.coalesce(func.sum(records.c.cache_read_unreported), 0).label("cache_read_unreported"),
                func.coalesce(func.sum(records.c.output_tokens), 0).label("output_tokens"),
                func.coalesce(func.sum(image_count), 0).label("images"),
                func.coalesce(func.sum(unknown_images), 0).label("unknown_images"),
            ).select_from(records.join(CreditLog, CreditLog.id == records.c.id)).group_by(
                day_index, records.c.model_id, tool_id, *([records.c.user_id] if by_user else []),
            )
        ).all()
    return (
        [
            {
                "day": int(row.day or 0),
                **({"user_id": row.user_id} if by_user else {}),
                "model_id": row.model_id,
                "model_name": row.model_name,
                "tool_id": row.tool_id,
                "requests": int(row.requests or 0),
                "token_requests": int(row.token_requests or 0),
                "token_request_tokens": int(row.token_request_tokens or 0),
                "cost": Decimal(str(row.cost or 0)),
                "tokens": int(row.tokens or 0),
                "input_tokens": int(row.input_tokens or 0),
                "uncached_input_tokens": int(row.uncached_input_tokens or 0),
                "cache_read_tokens": int(row.cache_read_tokens or 0),
                "cache_write_tokens": int(row.cache_write_tokens or 0),
                "cache_read_unreported": int(row.cache_read_unreported or 0),
                "output_tokens": int(row.output_tokens or 0),
                "images": int(row.images or 0),
                "unknown_images": int(row.unknown_images or 0),
            }
            for row in rows
        ],
        aliases,
        presentation,
    )


def build_billing_report(start: int, end: int, user_ids: Optional[list[str]] = None, *, db=None) -> dict:
    """Admin totals and account ranking from the same aggregates as personal usage."""
    tz_name = DEFAULT_SUBSCRIPTION_TIMEZONE
    buckets = calendar_buckets((start, end), tz_name)
    rows, _, presentation = query_usage_rows(
        None, start, end, buckets=buckets, user_ids=user_ids, by_user=True, db=db,
    )
    usage = summarize_window(
        rows, (start, end), origin=start, tz_name=tz_name,
        presentation=presentation, buckets=buckets,
    )
    models = usage.pop("_models")
    total_cost = usage.pop("_cost")
    users: dict[str, dict] = {}
    for row in rows:
        account = users.setdefault(row["user_id"], {
            "user_id": row["user_id"], "total_credit": Decimal("0"),
            "total_tokens": 0, "requests": 0, "input_tokens": 0,
            "cache_read_tokens": 0, "cache_read_unreported": 0,
        })
        account["total_credit"] += row["cost"]
        account["total_tokens"] += row["tokens"]
        for field in ("requests", "input_tokens", "cache_read_tokens", "cache_read_unreported"):
            account[field] += row[field]
    for account in users.values():
        account["total_credit"] = float(account["total_credit"])
        account["cache_hit_rate"] = (
            account["cache_read_tokens"] / account["input_tokens"]
            if account["input_tokens"] > 0 and not account["cache_read_unreported"] else None
        )
    return {
        "total_tokens": usage["tokens"], "total_credit": float(total_cost),
        "model_cost_pie": [{"name": model["name"], "value": float(model["cost"])} for model in models],
        "model_token_pie": [{"name": model["name"], "value": model["tokens"]} for model in models],
        "user_rows": sorted(users.values(), key=lambda account: (-account["total_credit"], account["user_id"])),
        "usage": usage,
    }


def _money(value: Decimal) -> float:
    return float(round(Decimal(value), 6))


def summarize_window(
    rows: Iterable[dict],
    window: tuple[int, int],
    *,
    origin: int,
    tz_name: str,
    presentation: Optional[dict] = None,
    buckets: Optional[list[tuple[int, int]]] = None,
) -> dict[str, Any]:
    """Fold day/model rows into one window's totals, model split and day series.

    ``origin`` is the epoch that day index 0 refers to. The day series covers
    the whole window; days without charges, including future ones, are 0.
    """
    start, end = int(window[0]), int(window[1])
    presentation = presentation or {}
    if buckets is not None:
        indices = [index for index, (lower, upper) in enumerate(buckets) if lower >= start and upper <= end]
        first_day = indices[0] if indices else 0
        last_day = indices[-1] if indices else -1
    else:
        first_day = (start - origin) // DAY
        last_day = (end - origin - 1) // DAY

    total_cost = Decimal("0")
    total_requests = 0
    total_token_requests = 0
    total_request_tokens = 0
    total_tokens = 0
    total_input_tokens = 0
    total_uncached_input_tokens = 0
    total_cache_read_tokens = 0
    total_cache_write_tokens = 0
    total_cache_read_unreported = 0
    total_output_tokens = 0
    total_images = 0
    unknown_images = 0
    models: dict[str, dict] = {}
    tools: dict[str, dict] = {}
    days: dict[int, dict] = {}
    for row in rows:
        if not (first_day <= row["day"] <= last_day):
            continue
        cost = Decimal(row["cost"])
        total_cost += cost
        total_requests += row["requests"]
        total_token_requests += row.get("token_requests", 0)
        total_request_tokens += row.get("token_request_tokens", 0)
        total_tokens += row["tokens"]
        total_input_tokens += row.get("input_tokens", 0)
        total_uncached_input_tokens += row.get("uncached_input_tokens", 0)
        total_cache_read_tokens += row.get("cache_read_tokens", 0)
        total_cache_write_tokens += row.get("cache_write_tokens", 0)
        total_cache_read_unreported += row.get("cache_read_unreported", 0)
        total_output_tokens += row.get("output_tokens", 0)
        total_images += row.get("images", 0)
        unknown_images += row.get("unknown_images", 0)
        model_id = row["model_id"]
        model = models.setdefault(model_id, {
            "id": model_id,
            "name": (presentation.get(model_id) or {}).get("name") or row.get("model_name") or model_id,
            "cost": Decimal("0"), "requests": 0, "tokens": 0,
            "input_tokens": 0, "uncached_input_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
            "cache_read_unreported": 0,
        })
        model["cost"] += cost
        model["requests"] += row["requests"]
        model["tokens"] += row["tokens"]
        model["input_tokens"] += row.get("input_tokens", 0)
        model["uncached_input_tokens"] += row.get("uncached_input_tokens", 0)
        model["cache_read_tokens"] += row.get("cache_read_tokens", 0)
        model["cache_write_tokens"] += row.get("cache_write_tokens", 0)
        model["cache_read_unreported"] += row.get("cache_read_unreported", 0)
        model["output_tokens"] += row.get("output_tokens", 0)
        day = days.setdefault(row["day"], {
            "cost": Decimal("0"), "requests": 0, "tokens": 0,
            "input_tokens": 0, "uncached_input_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
            "cache_read_unreported": 0,
            "models": {},
            "tools": {},
            "token_requests": 0,
            "token_request_tokens": 0,
        })
        day["cost"] += cost
        day["requests"] += row["requests"]
        day["token_requests"] += row.get("token_requests", 0)
        day["token_request_tokens"] += row.get("token_request_tokens", 0)
        day["tokens"] += row["tokens"]
        day["input_tokens"] += row.get("input_tokens", 0)
        day["uncached_input_tokens"] += row.get("uncached_input_tokens", 0)
        day["cache_read_tokens"] += row.get("cache_read_tokens", 0)
        day["cache_write_tokens"] += row.get("cache_write_tokens", 0)
        day["cache_read_unreported"] += row.get("cache_read_unreported", 0)
        day["output_tokens"] += row.get("output_tokens", 0)
        if row.get("tool_id"):
            for totals in (tools, day["tools"]):
                tool = totals.setdefault(row["tool_id"], {
                    "id": row["tool_id"], "requests": 0, "cost": Decimal("0"),
                })
                tool["requests"] += row["requests"]
                tool["cost"] += cost
        day_model = day["models"].setdefault(model_id, {
            "id": model_id, "name": model["name"], "cost": Decimal("0"), "requests": 0, "tokens": 0,
            "input_tokens": 0, "uncached_input_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
            "cache_read_unreported": 0,
        })
        day_model["cost"] += cost
        day_model["requests"] += row["requests"]
        day_model["tokens"] += row["tokens"]
        day_model["input_tokens"] += row.get("input_tokens", 0)
        day_model["uncached_input_tokens"] += row.get("uncached_input_tokens", 0)
        day_model["cache_read_tokens"] += row.get("cache_read_tokens", 0)
        day_model["cache_write_tokens"] += row.get("cache_write_tokens", 0)
        day_model["cache_read_unreported"] += row.get("cache_read_unreported", 0)
        day_model["output_tokens"] += row.get("output_tokens", 0)

    by_day = []
    for index in range(first_day, last_day + 1):
        bucket_start = buckets[index][0] if buckets is not None else max(start, origin + index * DAY)
        bucket_end = buckets[index][1] if buckets is not None else min(end, origin + (index + 1) * DAY)
        values = days.get(index, {
            "cost": Decimal("0"), "requests": 0, "tokens": 0,
            "input_tokens": 0, "uncached_input_tokens": 0,
            "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
            "cache_read_unreported": 0,
            "models": {},
            "tools": {},
            "token_requests": 0,
            "token_request_tokens": 0,
        })
        by_day.append({
            "date": _local(bucket_start, tz_name).strftime("%Y-%m-%d"),
            "start": bucket_start,
            "end": bucket_end,
            "cost": _money(values["cost"]),
            "requests": values["requests"],
            "token_requests": values["token_requests"],
            "token_request_tokens": values["token_request_tokens"],
            "tokens": values["tokens"],
            "input_tokens": values["input_tokens"],
            "uncached_input_tokens": values["uncached_input_tokens"],
            "cache_read_tokens": values["cache_read_tokens"],
            "cache_write_tokens": values["cache_write_tokens"],
            "token_breakdown_available": not bool(values["cache_read_unreported"]),
            "cache_hit_rate": (
                values["cache_read_tokens"] / values["input_tokens"]
                if values["input_tokens"] > 0 and not values["cache_read_unreported"] else None
            ),
            "output_tokens": values["output_tokens"],
            "by_model": _model_split(values["models"].values(), values["cost"])[1],
            "by_model_metrics": _model_metrics(values["models"].values(), values["cost"]),
            "by_tool": _tool_split(values["tools"].values()),
        })

    ordered, by_model = _model_split(models.values(), total_cost)

    return {
        "start": start,
        "end": end,
        "total_cost": _money(total_cost),
        "requests": total_requests,
        "token_requests": total_token_requests,
        "token_request_tokens": total_request_tokens,
        "tokens": total_tokens,
        "input_tokens": total_input_tokens,
        "uncached_input_tokens": total_uncached_input_tokens,
        "cache_read_tokens": total_cache_read_tokens,
        "cache_write_tokens": total_cache_write_tokens,
        "output_tokens": total_output_tokens,
        "token_breakdown_available": not bool(total_cache_read_unreported),
        "cache_hit_rate": (
            total_cache_read_tokens / total_input_tokens
            if total_input_tokens > 0 and not total_cache_read_unreported else None
        ),
        "images": None if unknown_images else total_images,
        "by_model": by_model,
        "by_model_metrics": _model_metrics(models.values(), total_cost),
        "by_tool": _tool_split(tools.values()),
        "active_days": sum(day["requests"] > 0 for day in by_day),
        "by_day": by_day,
        "_cost": total_cost,
        "_models": ordered,
    }


def _model_metrics(models, total_cost: Decimal) -> dict[str, list[dict]]:
    return {metric: _model_split(models, total_cost, metric=metric)[1] for metric in ("tokens", "requests")}


def _tool_split(tools) -> list[dict]:
    """A tool request is one settled receipt, independent of image count."""
    ordered = sorted(tools, key=lambda item: (-item["cost"], item["id"]))
    return [{"id": tool["id"], "requests": tool["requests"], "cost": _money(tool["cost"])} for tool in ordered]


def _model_split(models, total_cost: Decimal, *, metric: str = "cost") -> tuple[list[dict], list[dict]]:
    """Rank before folding, so Token/request leaders are never lost in a cost tail."""
    ordered = sorted(models, key=lambda item: (-item.get(metric, 0), -item["cost"], -item["requests"], str(item["id"])))

    def serialize(item: dict) -> dict:
        input_tokens = int(item.get("input_tokens", 0) or 0)
        cache_read_tokens = int(item.get("cache_read_tokens", 0) or 0)
        item_cost = item["cost"]
        return {
            "id": item["id"],
            "name": item["name"],
            "cost": _money(item_cost),
            "requests": item["requests"],
            "tokens": item.get("tokens", 0),
            "input_tokens": input_tokens,
            "uncached_input_tokens": int(item.get("uncached_input_tokens", 0) or 0),
            "cache_read_tokens": cache_read_tokens,
            "cache_write_tokens": int(item.get("cache_write_tokens", 0) or 0),
            "output_tokens": int(item.get("output_tokens", 0) or 0),
            "cache_hit_rate": (
                cache_read_tokens / input_tokens
                if input_tokens > 0 and not item.get("cache_read_unreported", 0) else None
            ),
            "share": float(round(item_cost / total_cost, 4)) if total_cost > 0 else 0.0,
            "avg_cost": _money(item_cost / item["requests"]) if item["requests"] else 0.0,
        }

    by_model = [serialize(item) for item in ordered]
    if len(ordered) > MAX_MODELS:
        rest = by_model[MAX_MODELS - 1:]
        rest_cost = sum((Decimal(str(item["cost"])) for item in rest), Decimal("0"))
        rest_requests = sum(item["requests"] for item in rest)
        rest_input = sum(int(item.get("input_tokens", 0) or 0) for item in rest)
        rest_cache_read = sum(int(item.get("cache_read_tokens", 0) or 0) for item in rest)
        by_model = by_model[: MAX_MODELS - 1] + [{
            "id": None,
            "name": None,
            "other": True,
            "cost": _money(rest_cost),
            "requests": rest_requests,
            "tokens": sum(item.get("tokens", 0) for item in rest),
            "input_tokens": rest_input,
            "uncached_input_tokens": sum(int(item.get("uncached_input_tokens", 0) or 0) for item in rest),
            "cache_read_tokens": rest_cache_read,
            "cache_write_tokens": sum(int(item.get("cache_write_tokens", 0) or 0) for item in rest),
            "output_tokens": sum(int(item.get("output_tokens", 0) or 0) for item in rest),
            "cache_hit_rate": (
                rest_cache_read / rest_input
                if rest_input > 0 and not any(
                    item.get("cache_read_unreported", 0) for item in ordered[MAX_MODELS - 1:]
                ) else None
            ),
            "share": float(round(sum(Decimal(str(item["share"])) for item in rest), 4)),
            "avg_cost": 0.0,
        }]
    return ordered, by_model


def project_window(
    summary: dict, *, now: int, balance: Optional[Decimal], basis: str
) -> dict[str, Any]:
    """Project spend for the current window from the pace so far.

    The pace uses at least a quarter of the window (capped at one day) as the
    elapsed time, so one request right after the reset is not extrapolated.
    """
    start, end = int(summary["start"]), int(summary["end"])
    length = max(1, end - start)
    elapsed = max(0, min(int(now), end) - start)
    remaining = max(0, end - int(now))
    min_elapsed = min(DAY, max(1, length // 4))
    effective = max(elapsed, min_elapsed)
    cost: Decimal = summary["_cost"]
    rate = cost / Decimal(effective)  # per second
    daily = rate * DAY

    result: dict[str, Any] = {
        "elapsed_seconds": elapsed,
        "remaining_seconds": remaining,
        "daily_average": _money(daily),
        "projected_total": _money(cost + rate * remaining),
        "runout_at": None,
        "runs_out_early": False,
        "days_early": 0,
    }
    if balance is None:
        return result
    balance = Decimal(balance)
    if balance <= 0:
        result["runout_at"] = int(now)
    elif rate > 0:
        result["runout_at"] = int(now) + int(balance / rate)
    else:
        return result
    if basis == "subscription" and result["runout_at"] < end:
        result["runs_out_early"] = True
        result["days_early"] = max(0, -(-(end - result["runout_at"]) // DAY))
    return result


def _fmt_credit(value) -> str:
    value = Decimal(str(value))
    magnitude = abs(value)
    places = Decimal("0.01") if magnitude >= 1 else Decimal("0.0001") if magnitude >= Decimal("0.01") else Decimal("0.000001")
    text = format(value.quantize(places), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _fmt_date(epoch: int, tz_name: str) -> str:
    return _local(int(epoch), tz_name).strftime("%Y-%m-%d %H:%M")


def _canonical_ids(model_ids: Optional[Iterable[str]], aliases: dict[str, str]) -> Optional[set[str]]:
    if model_ids is None:
        return None
    return {aliases.get(model_id, model_id) for model_id in model_ids if model_id}


def build_suggestions(
    *,
    current: dict,
    previous: dict,
    projection: dict,
    balance: Optional[Decimal],
    quota: Optional[Decimal],
    reset_cards: int,
    active: bool,
    tz_name: str,
    lang: str,
    now: int,
    allowed_model_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Deterministic, ordered usage advice. Each item carries a stable ``code``."""
    zh = (lang or "").lower().startswith("zh")
    items: list[dict[str, Any]] = []

    def add(code: str, level: str, text_zh: str, text_en: str, **params):
        items.append({
            "code": code,
            "level": level,
            "message": text_zh if zh else text_en,
            "params": params,
        })

    cost: Decimal = current["_cost"]
    models: list[dict] = current["_models"]
    balance_value = Decimal(balance) if balance is not None else None
    quota_value = Decimal(quota) if quota is not None and Decimal(quota) > 0 else None
    exhausted = active and balance_value is not None and balance_value <= 0
    early = active and projection.get("runs_out_early") and not exhausted

    if exhausted:
        add(
            "balance_exhausted", "warning",
            "本期余额已用完，下次自动更新前无法继续计费使用。",
            "This period's balance is used up until the next automatic update.",
        )
    elif early:
        runout = _fmt_date(projection["runout_at"], tz_name)
        days = int(projection["days_early"])
        add(
            "projected_early_exhaustion", "warning",
            f"按当前速度，余额预计在 {runout} 用完，比下次自动更新早约 {days} 天。",
            f"At the current pace the balance runs out around {runout}, about {days} day(s) before the next automatic update.",
            runout_at=projection["runout_at"], days_early=days,
        )

    low = (
        balance_value is not None and quota_value is not None
        and balance_value < quota_value * LOW_BALANCE_RATIO
    )
    if active and reset_cards > 0 and quota_value is not None and (exhausted or early or low):
        add(
            "reset_card_available", "info",
            f"你有 {reset_cards} 张重置卡，可将余额恢复到本期满额 {_fmt_credit(quota_value)}，下次自动更新时间不变。",
            f"You have {reset_cards} reset card(s); one restores the balance to this period's full quota {_fmt_credit(quota_value)} without moving the next automatic update.",
            reset_cards=reset_cards, quota=float(quota_value),
        )

    if cost > 0 and models:
        top = models[0]
        share = top["cost"] / cost
        if share >= TOP_MODEL_SHARE and top["requests"] >= TOP_MODEL_MIN_REQUESTS:
            percent = int((share * 100).to_integral_value())
            add(
                "top_model_share", "info",
                f"本期 {percent}% 的花费来自 {top['name']}。",
                f"{percent}% of this period's spend comes from {top['name']}.",
                model=top["name"], share=float(round(share, 4)),
            )

        pool = [m for m in models if m["requests"] >= ALTERNATIVE_MIN_REQUESTS]
        for m in previous.get("_models", []):
            if m["requests"] >= ALTERNATIVE_MIN_REQUESTS and m["id"] not in {p["id"] for p in pool}:
                pool.append(m)
        if allowed_model_ids is not None:
            pool = [m for m in pool if m["id"] in allowed_model_ids or m is top]
        if top["requests"] >= ALTERNATIVE_MIN_REQUESTS and len(pool) > 1:
            top_avg = top["cost"] / top["requests"]
            cheaper = sorted(
                (m for m in pool if m["id"] != top["id"] and m["requests"]),
                key=lambda m: (m["cost"] / m["requests"], str(m["id"])),
            )
            if cheaper and top_avg > 0:
                alt = cheaper[0]
                alt_avg = alt["cost"] / alt["requests"]
                if alt_avg <= top_avg * ALTERNATIVE_MAX_RATIO:
                    ratio = int((top_avg / alt_avg).to_integral_value()) if alt_avg > 0 else None
                    add(
                        "cheaper_alternative", "tip",
                        (
                            f"{top['name']} 每次请求平均 {_fmt_credit(top_avg)}，"
                            f"你用过的 {alt['name']} 平均 {_fmt_credit(alt_avg)}"
                            + (f"（约便宜 {ratio} 倍）" if ratio else "")
                            + "。简单任务可以改用它。"
                        ),
                        (
                            f"{top['name']} averages {_fmt_credit(top_avg)} per request; "
                            f"{alt['name']}, which you have used, averages {_fmt_credit(alt_avg)}"
                            + (f" (about {ratio}x cheaper)" if ratio else "")
                            + ". Consider it for simpler tasks."
                        ),
                        model=top["name"], alternative=alt["name"],
                        model_avg=_money(top_avg), alternative_avg=_money(alt_avg),
                    )

    previous_cost: Decimal = previous.get("_cost", Decimal("0"))
    elapsed = projection.get("elapsed_seconds") or 0
    length = max(1, int(current["end"]) - int(current["start"]))
    previous_length = max(1, int(previous["end"]) - int(previous["start"]))
    if previous_cost > 0 and elapsed >= min(DAY, length // 4):
        expected = previous_cost * Decimal(elapsed) / Decimal(previous_length)
        if expected > 0:
            change = (cost - expected) / expected
            percent = int((abs(change) * 100).to_integral_value())
            if change >= PACE_CHANGE_RATIO:
                add(
                    "pace_faster", "info",
                    f"按上期平均花费速度计算，本期到目前的花费高约 {percent}%。",
                    f"Spend so far is about {percent}% above the previous period's average pace.",
                    change=float(round(change, 4)),
                )
            elif change <= -PACE_CHANGE_RATIO:
                add(
                    "pace_slower", "info",
                    f"按上期平均花费速度计算，本期到目前的花费低约 {percent}%。",
                    f"Spend so far is about {percent}% below the previous period's average pace.",
                    change=float(round(change, 4)),
                )

    if cost <= 0:
        add(
            "no_usage", "info",
            "本期还没有计费记录。",
            "No billed usage in this period yet.",
        )
    elif active and not exhausted and not early and quota_value is not None:
        add(
            "on_track", "success",
            "按当前速度，额度够用到下次自动更新。",
            "At the current pace, the quota lasts until the next automatic update.",
        )

    return items[:MAX_SUGGESTIONS]


def _public(summary: dict) -> dict:
    return {key: value for key, value in summary.items() if not key.startswith("_")}


def build_usage_report(
    *,
    user_id: str,
    subscription,
    balance: Optional[Decimal],
    reset_cards: int,
    now: int,
    lang: str = "",
    allowed_model_ids: Optional[Iterable[str]] = None,
    basis: str = "subscription",
) -> dict[str, Any]:
    windows = compute_usage_windows(subscription, now, basis)
    tz_name = windows["timezone"]
    current_window, previous_window = windows["current"], windows["previous"]
    origin = previous_window[0]
    buckets = calendar_buckets(previous_window, tz_name) + calendar_buckets(current_window, tz_name)
    rows, aliases, presentation = query_usage_rows(user_id, origin, current_window[1], buckets=buckets)

    current = summarize_window(
        rows, current_window, origin=origin, tz_name=tz_name,
        presentation=presentation, buckets=buckets,
    )
    previous = summarize_window(
        rows, previous_window, origin=origin, tz_name=tz_name, presentation=presentation, buckets=buckets,
    )
    active = windows["basis"] == "subscription"
    quota = None
    if active:
        info = get_balance_reset_info(subscription, now)
        quota = Decimal(info["reset_credit"]) if info and info.get("reset_credit") else None
    projection = project_window(current, now=now, balance=balance, basis=windows["basis"])
    suggestions = build_suggestions(
        current=current, previous=previous, projection=projection,
        balance=balance, quota=quota, reset_cards=int(reset_cards or 0),
        active=active, tz_name=tz_name, lang=lang, now=now,
        allowed_model_ids=_canonical_ids(allowed_model_ids, aliases),
    )
    return {
        "now": int(now),
        "timezone": tz_name,
        "basis": windows["basis"],
        "interval_days": windows["interval_days"],
        "next_reset_at": windows["next_reset_at"],
        "quota": float(quota) if quota is not None else None,
        "balance": _money(balance) if balance is not None else None,
        "reset_cards": int(reset_cards or 0),
        "current": {**_public(current), "projection": projection},
        "previous": _public(previous),
        "suggestions": suggestions,
    }
