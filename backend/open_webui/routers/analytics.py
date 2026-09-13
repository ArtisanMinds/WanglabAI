from typing import Optional
from datetime import UTC, datetime, timedelta
from collections import defaultdict
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from open_webui.models.chat_messages import ChatMessages, ChatMessageModel
from open_webui.models.chats import Chat
from open_webui.models.users import User
from open_webui.models.feedbacks import Feedback
from open_webui.utils.auth import get_admin_user
from open_webui.internal.db import get_session
from open_webui.utils.conversation_analytics import analytics_model_catalog, conversation_records, grouped_usage
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

router = APIRouter()


####################
# Response Models
####################


class ModelAnalyticsEntry(BaseModel):
    model_id: str
    count: int
    name: Optional[str] = None
    icon_url: Optional[str] = None


class ModelAnalyticsResponse(BaseModel):
    models: list[ModelAnalyticsEntry]


class UserAnalyticsEntry(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None
    count: int
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class UserAnalyticsResponse(BaseModel):
    users: list[UserAnalyticsEntry]


####################
# Endpoints
####################


@router.get("/models", response_model=ModelAnalyticsResponse)
def get_model_analytics(
    start_date: Optional[int] = Query(None, description="Start timestamp (epoch)"),
    end_date: Optional[int] = Query(None, description="End timestamp (epoch)"),
    group_id: Optional[str] = Query(None, description="Filter by user group ID"),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get message counts per model."""
    aliases, presentation = analytics_model_catalog(db)
    records = conversation_records(
        start_date=start_date, end_date=end_date, group_id=group_id, model_aliases=aliases,
    )
    counts = db.execute(
        select(records.c.model_id, func.count().label("count"))
        .group_by(records.c.model_id)
        .order_by(func.count().desc(), records.c.model_id)
    )
    models = [
        ModelAnalyticsEntry(model_id=row.model_id, count=row.count, **presentation.get(row.model_id, {}))
        for row in counts
    ]
    return ModelAnalyticsResponse(models=models)


@router.get("/users", response_model=UserAnalyticsResponse)
def get_user_analytics(
    start_date: Optional[int] = Query(None, description="Start timestamp (epoch)"),
    end_date: Optional[int] = Query(None, description="End timestamp (epoch)"),
    group_id: Optional[str] = Query(None, description="Filter by user group ID"),
    limit: int = Query(50, description="Max users to return"),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get message counts and token usage per user with user info."""
    records = conversation_records(
        start_date=start_date, end_date=end_date, group_id=group_id
    )
    totals = grouped_usage(records, records.c.user_id).subquery()
    rows = db.execute(
        select(totals, User.name, User.email)
        .select_from(totals)
        .outerjoin(User, User.id == totals.c.user_id)
        .order_by(totals.c.message_count.desc(), totals.c.user_id)
        .limit(limit)
    )
    users = []
    for row in rows:
        users.append(
            UserAnalyticsEntry(
                user_id=row.user_id,
                name=row.name,
                email=row.email,
                count=row.message_count,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                total_tokens=row.total_tokens,
            )
        )

    return UserAnalyticsResponse(users=users)


@router.get("/messages", response_model=list[ChatMessageModel])
def get_messages(
    model_id: Optional[str] = Query(None, description="Filter by model ID"),
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    chat_id: Optional[str] = Query(None, description="Filter by chat ID"),
    start_date: Optional[int] = Query(None, description="Start timestamp (epoch)"),
    end_date: Optional[int] = Query(None, description="End timestamp (epoch)"),
    skip: int = Query(0),
    limit: int = Query(50, le=100),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Query messages with filters."""
    if chat_id:
        return ChatMessages.get_messages_by_chat_id(chat_id=chat_id, db=db)
    elif model_id:
        return ChatMessages.get_messages_by_model_id(
            model_id=model_id,
            start_date=start_date,
            end_date=end_date,
            skip=skip,
            limit=limit,
            db=db,
        )
    elif user_id:
        return ChatMessages.get_messages_by_user_id(
            user_id=user_id, skip=skip, limit=limit, db=db
        )
    else:
        # Return empty if no filter specified
        return []


class SummaryResponse(BaseModel):
    total_messages: int
    total_chats: int
    total_models: int
    total_users: int


@router.get("/summary", response_model=SummaryResponse)
def get_summary(
    start_date: Optional[int] = Query(None, description="Start timestamp (epoch)"),
    end_date: Optional[int] = Query(None, description="End timestamp (epoch)"),
    group_id: Optional[str] = Query(None, description="Filter by user group ID"),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get summary statistics for the dashboard."""
    aliases, _ = analytics_model_catalog(db)
    records = conversation_records(
        start_date=start_date, end_date=end_date, group_id=group_id, model_aliases=aliases,
    )
    totals = db.execute(
        select(
            func.count().label("total_messages"),
            func.count(func.distinct(records.c.chat_id)).label("total_chats"),
            func.count(func.distinct(records.c.model_id)).label("total_models"),
            func.count(func.distinct(records.c.user_id)).label("total_users"),
        ).select_from(records)
    ).one()
    return SummaryResponse(**totals._mapping)


class DailyStatsEntry(BaseModel):
    date: str
    models: dict[str, int]


class DailyStatsResponse(BaseModel):
    data: list[DailyStatsEntry]


@router.get("/daily", response_model=DailyStatsResponse)
def get_daily_stats(
    start_date: Optional[int] = Query(None, description="Start timestamp (epoch)"),
    end_date: Optional[int] = Query(None, description="End timestamp (epoch)"),
    group_id: Optional[str] = Query(None, description="Filter by user group ID"),
    granularity: str = Query("daily", description="Granularity: 'hourly' or 'daily'"),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get message counts grouped by model for time-series chart."""
    aliases, _ = analytics_model_catalog(db)
    records = conversation_records(
        start_date=start_date, end_date=end_date, group_id=group_id, model_aliases=aliases,
    )
    period = 3600 if granularity == "hourly" else 86400
    date_format = "%Y-%m-%d %H:00" if granularity == "hourly" else "%Y-%m-%d"
    bucket = (records.c.created_at // period) * period
    rows = db.execute(
        select(bucket.label("timestamp"), records.c.model_id, func.count().label("count"))
        .group_by(bucket, records.c.model_id)
    )
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        date = datetime.fromtimestamp(row.timestamp, UTC).strftime(date_format)
        counts.setdefault(date, {})[row.model_id] = row.count
    if start_date is not None and end_date is not None:
        for timestamp in range(start_date // period * period, end_date + 1, period):
            date = datetime.fromtimestamp(timestamp, UTC).strftime(date_format)
            counts.setdefault(date, {})
    return DailyStatsResponse(
        data=[
            DailyStatsEntry(date=date, models=models)
            for date, models in sorted(counts.items())
        ]
    )


class TokenUsageEntry(BaseModel):
    model_id: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    message_count: int


class TokenUsageResponse(BaseModel):
    models: list[TokenUsageEntry]
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int


@router.get("/tokens", response_model=TokenUsageResponse)
def get_token_usage(
    start_date: Optional[int] = Query(None),
    end_date: Optional[int] = Query(None),
    group_id: Optional[str] = Query(None, description="Filter by user group ID"),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get token usage aggregated by model."""
    aliases, _ = analytics_model_catalog(db)
    records = conversation_records(
        start_date=start_date, end_date=end_date, group_id=group_id, model_aliases=aliases,
    )
    usage = db.execute(grouped_usage(records, records.c.model_id))
    models = [
        TokenUsageEntry(**row._mapping)
        for row in usage
    ]
    models.sort(key=lambda entry: (-entry.total_tokens, entry.model_id))

    total_input = sum(m.input_tokens for m in models)
    total_output = sum(m.output_tokens for m in models)

    return TokenUsageResponse(
        models=models,
        total_input_tokens=total_input,
        total_output_tokens=total_output,
        total_tokens=sum(model.total_tokens for model in models),
    )


####################
# Model Chats Browser
####################


class ModelChatEntry(BaseModel):
    chat_id: str
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    first_message: Optional[str] = None
    updated_at: int


class ModelChatsResponse(BaseModel):
    chats: list[ModelChatEntry]
    total: int


@router.get("/models/{model_id:path}/chats", response_model=ModelChatsResponse)
def get_model_chats(
    model_id: str,
    start_date: Optional[int] = Query(None),
    end_date: Optional[int] = Query(None),
    skip: int = Query(0),
    limit: int = Query(50, le=100),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get chats that used a specific model, with preview and feedback info."""

    aliases, _ = analytics_model_catalog(db)
    records = conversation_records(start_date=start_date, end_date=end_date, model_aliases=aliases)
    activity = (
        select(records.c.chat_id, func.max(records.c.created_at).label("updated_at"))
        .where(records.c.model_id == aliases.get(model_id, model_id))
        .group_by(records.c.chat_id)
        .subquery()
    )
    query = (
        select(
            Chat.id.label("chat_id"),
            Chat.user_id,
            User.name.label("user_name"),
            Chat.title.label("first_message"),
            activity.c.updated_at,
        )
        .select_from(Chat)
        .join(activity, activity.c.chat_id == Chat.id)
        .outerjoin(User, User.id == Chat.user_id)
    )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(
        query.order_by(activity.c.updated_at.desc(), Chat.id).offset(skip).limit(limit)
    )
    return ModelChatsResponse(
        chats=[ModelChatEntry(**row._mapping) for row in rows],
        total=total,
    )


####################
# Model Overview
####################


class HistoryEntry(BaseModel):
    date: str
    won: int = 0
    lost: int = 0


class TagEntry(BaseModel):
    tag: str
    count: int


class ModelOverviewResponse(BaseModel):
    history: list[HistoryEntry]
    tags: list[TagEntry]


@router.get("/models/{model_id:path}/overview", response_model=ModelOverviewResponse)
def get_model_overview(
    model_id: str,
    days: int = Query(30, description="Number of days of history (0 for all)"),
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    """Get model overview with feedback history and chat tags."""

    aliases, _ = analytics_model_catalog(db)
    canonical = aliases.get(model_id, model_id)
    model_ids = {canonical, *(alias for alias, target in aliases.items() if target == canonical)}
    records = conversation_records(model_aliases=aliases)
    chat_ids = select(records.c.chat_id).where(records.c.model_id == canonical).distinct()

    # Get feedback history per day
    history_counts: dict[str, dict] = defaultdict(lambda: {"won": 0, "lost": 0})

    # Calculate start date for history
    now = datetime.now()
    start_dt = None
    if days > 0:
        start_dt = now - timedelta(days=days)

    feedback_query = select(Feedback.created_at, Feedback.data).where(
        Feedback.meta["chat_id"].as_string().in_(chat_ids),
        or_(
            Feedback.data["model_id"].as_string().in_(model_ids),
            Feedback.data["model_id"].as_string().is_(None),
        ),
    )
    if start_dt:
        feedback_query = feedback_query.where(Feedback.created_at >= start_dt.timestamp())
    for created_at, data in db.execute(feedback_query):
        rating = (data or {}).get("rating")
        date_str = datetime.fromtimestamp(created_at).strftime("%Y-%m-%d")
        if rating == 1:
            history_counts[date_str]["won"] += 1
        elif rating == -1:
            history_counts[date_str]["lost"] += 1

    # Fill in missing days
    history = []
    if history_counts or days > 0:
        end_dt = now
        if days > 0:
            current = start_dt
        elif history_counts:
            # Find earliest date
            min_date = min(history_counts.keys())
            current = datetime.strptime(min_date, "%Y-%m-%d")
        else:
            current = now

        while current <= end_dt:
            date_str = current.strftime("%Y-%m-%d")
            counts = history_counts.get(date_str, {"won": 0, "lost": 0})
            history.append(
                HistoryEntry(
                    date=date_str,
                    won=counts["won"],
                    lost=counts["lost"],
                )
            )
            current += timedelta(days=1)

    # Get chat tags
    tag_counts: dict[str, int] = defaultdict(int)
    for metadata in db.scalars(select(Chat.meta).where(Chat.id.in_(chat_ids))):
        for tag in (metadata or {}).get("tags", []):
            if isinstance(tag, str):
                tag_counts[tag] += 1

    # Sort by count and take top 10
    tags = [
        TagEntry(tag=tag, count=count)
        for tag, count in sorted(tag_counts.items(), key=lambda x: -x[1])[:10]
    ]

    return ModelOverviewResponse(history=history, tags=tags)
