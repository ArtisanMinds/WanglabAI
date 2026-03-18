import logging
import time
import uuid
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa
from sqlalchemy import JSON, BigInteger, Column, Numeric, String, Text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from open_webui.env import GLOBAL_LOG_LEVEL
from open_webui.internal.db import Base, get_db

logger = logging.getLogger(__name__)
logger.setLevel(GLOBAL_LOG_LEVEL)


class UserSubscription(Base):
    __tablename__ = "user_subscription"

    id = Column(String, primary_key=True)
    user_id = Column(String, unique=True, index=True, nullable=False)

    plan = Column(String, nullable=False)
    starts_at = Column(BigInteger, nullable=False)
    ends_at = Column(BigInteger, nullable=False)

    timezone = Column(String, nullable=False, default="Asia/Shanghai")

    balance_reset_interval_days = Column(BigInteger, nullable=True)
    balance_reset_anchor_at = Column(BigInteger, nullable=True)
    balance_reset_credit = Column(Numeric(precision=24, scale=12), nullable=True)
    balance_reset_last_at = Column(BigInteger, nullable=True)
    balance_reset_time_of_day = Column(BigInteger, nullable=True)
    balance_reset_mode = Column(String, nullable=True)

    daily_reset_credit = Column(Numeric(precision=24, scale=12), nullable=True)
    daily_reset_last_at = Column(BigInteger, nullable=True)
    credit_cleared_at = Column(BigInteger, nullable=True)

    note = Column(Text, nullable=True)

    updated_at = Column(BigInteger, nullable=False)
    created_at = Column(BigInteger, nullable=False)


class UserSubscriptionModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    user_id: str

    plan: str = Field(default="custom")
    starts_at: int = Field(default_factory=lambda: int(time.time()))
    ends_at: int = Field(default_factory=lambda: int(time.time()))

    timezone: str = Field(default="Asia/Shanghai")

    balance_reset_interval_days: Optional[int] = None
    balance_reset_anchor_at: Optional[int] = None
    balance_reset_credit: Optional[Decimal] = None
    balance_reset_last_at: Optional[int] = None
    balance_reset_time_of_day: Optional[int] = None
    balance_reset_mode: Optional[str] = Field(default="reset_to")

    daily_reset_credit: Optional[Decimal] = None
    daily_reset_last_at: Optional[int] = None
    credit_cleared_at: Optional[int] = None

    note: Optional[str] = None

    updated_at: int = Field(default_factory=lambda: int(time.time()))
    created_at: int = Field(default_factory=lambda: int(time.time()))


class UserSubscriptionsTable:
    def get_subscription_by_user_id(self, user_id: str) -> Optional[UserSubscriptionModel]:
        try:
            with get_db() as db:
                sub = (
                    db.query(UserSubscription)
                    .filter(UserSubscription.user_id == user_id)
                    .first()
                )
                return UserSubscriptionModel.model_validate(sub) if sub else None
        except Exception as e:
            logger.exception("[get_subscription_by_user_id] failed for user_id=%s: %s", user_id, e)
            raise

    def upsert_subscription(
        self,
        user_id: str,
        plan: str,
        starts_at: int,
        ends_at: int,
        timezone: str = "Asia/Shanghai",
        balance_reset_interval_days: Optional[int] = None,
        balance_reset_anchor_at: Optional[int] = None,
        balance_reset_credit: Optional[Decimal] = None,
        balance_reset_last_at: Optional[int] = None,
        balance_reset_time_of_day: Optional[int] = None,
        balance_reset_mode: Optional[str] = "reset_to",
        note: Optional[str] = None,
    ) -> Optional[UserSubscriptionModel]:
        now = int(time.time())

        try:
            with get_db() as db:
                values = {
                    "id": uuid.uuid4().hex,
                    "user_id": user_id,
                    "plan": plan,
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "timezone": timezone,
                    "balance_reset_interval_days": balance_reset_interval_days,
                    "balance_reset_anchor_at": balance_reset_anchor_at,
                    "balance_reset_credit": balance_reset_credit,
                    "balance_reset_last_at": balance_reset_last_at,
                    "balance_reset_time_of_day": balance_reset_time_of_day,
                    "balance_reset_mode": balance_reset_mode,
                    "note": note,
                    "updated_at": now,
                    "created_at": now,
                }

                dialect = getattr(db.get_bind().dialect, "name", "")
                if dialect == "postgresql":
                    insert_stmt = pg_insert(UserSubscription).values(**values)
                elif dialect == "sqlite":
                    insert_stmt = sqlite_insert(UserSubscription).values(**values)
                else:
                    insert_stmt = None

                if insert_stmt is not None:
                    update_set = {
                        "plan": plan,
                        "starts_at": starts_at,
                        "ends_at": ends_at,
                        "timezone": timezone,
                        "balance_reset_interval_days": balance_reset_interval_days,
                        "balance_reset_anchor_at": balance_reset_anchor_at,
                        "balance_reset_credit": balance_reset_credit,
                        "balance_reset_last_at": balance_reset_last_at,
                        "balance_reset_time_of_day": balance_reset_time_of_day,
                        "balance_reset_mode": balance_reset_mode,
                        "note": note,
                        "updated_at": now,
                    }
                    stmt = insert_stmt.on_conflict_do_update(
                        index_elements=["user_id"],
                        set_=update_set,
                    )
                    db.execute(stmt)
                    db.commit()
                    return self.get_subscription_by_user_id(user_id=user_id)

                existing = (
                    db.query(UserSubscription)
                    .filter(UserSubscription.user_id == user_id)
                    .first()
                )
                if existing:
                    db.query(UserSubscription).filter(
                        UserSubscription.user_id == user_id
                    ).update(
                        {
                            **values,
                            "id": existing.id,
                            "created_at": existing.created_at,
                        },
                        synchronize_session=False,
                    )
                    db.commit()
                    return self.get_subscription_by_user_id(user_id=user_id)

                sub_model = UserSubscriptionModel(**values)
                db.add(UserSubscription(**sub_model.model_dump()))
                db.commit()
                return sub_model
        except Exception as e:
            logger.exception("[upsert_subscription] failed for user_id=%s: %s", user_id, e)
            raise

    def expire_subscription(
        self, user_id: str, ends_at: Optional[int] = None
    ) -> Optional[UserSubscriptionModel]:
        ends_at = ends_at or int(time.time())
        try:
            with get_db() as db:
                db.query(UserSubscription).filter(UserSubscription.user_id == user_id).update(
                    {"ends_at": ends_at, "updated_at": int(time.time())},
                    synchronize_session=False,
                )
                db.commit()
            return self.get_subscription_by_user_id(user_id=user_id)
        except Exception as e:
            logger.exception("[expire_subscription] failed for user_id=%s: %s", user_id, e)
            raise

    def mark_credit_cleared(self, user_id: str, at: Optional[int] = None) -> None:
        at = at or int(time.time())
        try:
            with get_db() as db:
                db.query(UserSubscription).filter(UserSubscription.user_id == user_id).update(
                    {"credit_cleared_at": at, "updated_at": int(time.time())},
                    synchronize_session=False,
                )
                db.commit()
        except Exception as e:
            logger.exception("[mark_credit_cleared] failed for user_id=%s: %s", user_id, e)
            return None

    def update_balance_reset_last_at(self, user_id: str, at: int) -> None:
        try:
            with get_db() as db:
                db.query(UserSubscription).filter(UserSubscription.user_id == user_id).update(
                    {
                        "balance_reset_last_at": at,
                        "updated_at": int(time.time()),
                    },
                    synchronize_session=False,
                )
                db.commit()
        except Exception as e:
            logger.exception("[update_balance_reset_last_at] failed for user_id=%s: %s", user_id, e)
            raise

    def update_balance_reset_last_at_if_older(
        self,
        user_id: str,
        new_at: int,
        must_be_older_than: int,
        *,
        active_after: Optional[int] = None,
    ) -> bool:
        try:
            with get_db() as db:
                q = db.query(UserSubscription).filter(UserSubscription.user_id == user_id)
                if active_after is not None:
                    q = q.filter(UserSubscription.ends_at > int(active_after))

                result = (
                    q.filter(
                        sa.or_(
                            UserSubscription.balance_reset_last_at.is_(None),
                            UserSubscription.balance_reset_last_at < must_be_older_than,
                        )
                    )
                    .update(
                        {
                            "balance_reset_last_at": new_at,
                            "updated_at": int(time.time()),
                        },
                        synchronize_session=False,
                    )
                )
                db.commit()
                return result > 0
        except Exception as e:
            logger.exception(
                "[update_balance_reset_last_at_if_older] failed for user_id=%s: %s",
                user_id,
                e,
            )
            raise


UserSubscriptions = UserSubscriptionsTable()


class SubscriptionEvent(Base):
    __tablename__ = "subscription_event"

    id = Column(String, primary_key=True)
    user_id = Column(String, index=True, nullable=False)
    admin_id = Column(String, index=True, nullable=True)
    action = Column(String, nullable=False)
    old = Column(JSON, nullable=True)
    new = Column(JSON, nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(BigInteger, index=True, nullable=False)


class SubscriptionEventModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    user_id: str
    admin_id: Optional[str] = None
    action: str
    old: Optional[dict] = None
    new: Optional[dict] = None
    note: Optional[str] = None
    created_at: int = Field(default_factory=lambda: int(time.time()))


class SubscriptionEventsTable:
    def create_event(
        self,
        *,
        user_id: str,
        action: str,
        admin_id: Optional[str] = None,
        old: Optional[dict] = None,
        new: Optional[dict] = None,
        note: Optional[str] = None,
    ) -> Optional[SubscriptionEventModel]:
        try:
            event = SubscriptionEventModel(
                user_id=user_id,
                admin_id=admin_id,
                action=action,
                old=old,
                new=new,
                note=note,
            )
            with get_db() as db:
                db.add(SubscriptionEvent(**event.model_dump()))
                db.commit()
            return event
        except Exception as e:
            logger.exception(
                "[subscription_event.create_event] failed for user_id=%s action=%s: %s",
                user_id,
                action,
                e,
            )
            return None

    def list_events_by_user_id(
        self, user_id: str, *, limit: int = 50, offset: int = 0
    ) -> list[SubscriptionEventModel]:
        try:
            limit = max(1, min(int(limit or 50), 200))
            offset = max(0, int(offset or 0))
            with get_db() as db:
                rows = (
                    db.query(SubscriptionEvent)
                    .filter(SubscriptionEvent.user_id == user_id)
                    .order_by(SubscriptionEvent.created_at.desc())
                    .offset(offset)
                    .limit(limit)
                    .all()
                )
                return [
                    SubscriptionEventModel.model_validate(row)
                    for row in (rows or [])
                    if row is not None
                ]
        except Exception as e:
            logger.exception("[subscription_event.list_events_by_user_id] failed: %s", e)
            return []

    def list_events_by_page(
        self,
        *,
        user_ids: Optional[list[str]] = None,
        note_query: Optional[str] = None,
        action: Optional[str] = None,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SubscriptionEventModel]:
        try:
            limit = max(1, min(int(limit or 50), 200))
            offset = max(0, int(offset or 0))

            with get_db() as db:
                query = db.query(SubscriptionEvent)
                if user_ids and note_query:
                    query = query.filter(
                        sa.or_(
                            SubscriptionEvent.user_id.in_(user_ids),
                            SubscriptionEvent.note.ilike(f"%{note_query}%"),
                        )
                    )
                elif user_ids:
                    query = query.filter(SubscriptionEvent.user_id.in_(user_ids))
                elif note_query:
                    query = query.filter(SubscriptionEvent.note.ilike(f"%{note_query}%"))
                if action:
                    query = query.filter(SubscriptionEvent.action == action)
                if start_time is not None and end_time is not None:
                    query = query.filter(
                        SubscriptionEvent.created_at >= int(start_time),
                        SubscriptionEvent.created_at <= int(end_time),
                    )

                rows = (
                    query.order_by(SubscriptionEvent.created_at.desc())
                    .offset(offset)
                    .limit(limit)
                    .all()
                )
                return [
                    SubscriptionEventModel.model_validate(row)
                    for row in (rows or [])
                    if row is not None
                ]
        except Exception as e:
            logger.exception("[subscription_event.list_events_by_page] failed: %s", e)
            return []

    def count_events(
        self,
        *,
        user_ids: Optional[list[str]] = None,
        note_query: Optional[str] = None,
        action: Optional[str] = None,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ) -> int:
        try:
            with get_db() as db:
                query = db.query(SubscriptionEvent)
                if user_ids and note_query:
                    query = query.filter(
                        sa.or_(
                            SubscriptionEvent.user_id.in_(user_ids),
                            SubscriptionEvent.note.ilike(f"%{note_query}%"),
                        )
                    )
                elif user_ids:
                    query = query.filter(SubscriptionEvent.user_id.in_(user_ids))
                elif note_query:
                    query = query.filter(SubscriptionEvent.note.ilike(f"%{note_query}%"))
                if action:
                    query = query.filter(SubscriptionEvent.action == action)
                if start_time is not None and end_time is not None:
                    query = query.filter(
                        SubscriptionEvent.created_at >= int(start_time),
                        SubscriptionEvent.created_at <= int(end_time),
                    )
                return int(query.count() or 0)
        except Exception as e:
            logger.exception("[subscription_event.count_events] failed: %s", e)
            return 0

    def get_events_by_time(
        self,
        start_time: int,
        end_time: int,
        user_ids: Optional[list[str]] = None,
    ) -> list[SubscriptionEventModel]:
        try:
            start_time = int(start_time or 0)
            end_time = int(end_time or 0)
            if start_time <= 0 or end_time <= 0 or end_time < start_time:
                return []

            with get_db() as db:
                query = db.query(SubscriptionEvent).filter(
                    SubscriptionEvent.created_at >= start_time,
                    SubscriptionEvent.created_at <= end_time,
                )
                if user_ids:
                    query = query.filter(SubscriptionEvent.user_id.in_(user_ids))

                rows = query.order_by(SubscriptionEvent.created_at.desc()).all()
                return [
                    SubscriptionEventModel.model_validate(row)
                    for row in (rows or [])
                    if row is not None
                ]
        except Exception as e:
            logger.exception("[subscription_event.get_events_by_time] failed: %s", e)
            return []

    def delete_events_before_timestamp(self, timestamp: int) -> int:
        try:
            timestamp = int(timestamp or 0)
            if timestamp <= 0:
                return 0
            with get_db() as db:
                result = (
                    db.query(SubscriptionEvent)
                    .filter(SubscriptionEvent.created_at < timestamp)
                    .delete(synchronize_session=False)
                )
                db.commit()
                return int(result or 0)
        except Exception as e:
            logger.exception(
                "[subscription_event.delete_events_before_timestamp] failed: %s", e
            )
            return 0


SubscriptionEvents = SubscriptionEventsTable()
