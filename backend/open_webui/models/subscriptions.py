import logging
import time
import uuid
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa
from sqlalchemy import JSON, BigInteger, Column, Integer, Numeric, String, Text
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

    # Reset cards granted automatically at each period start (0 = none).
    reset_cards_per_period = Column(Integer, nullable=False, default=0, server_default="0")
    # Period start whose automatic grant was claimed (idempotency marker).
    reset_cards_granted_at = Column(BigInteger, nullable=True)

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

    reset_cards_per_period: Optional[int] = 0
    reset_cards_granted_at: Optional[int] = None

    note: Optional[str] = None

    updated_at: int = Field(default_factory=lambda: int(time.time()))
    created_at: int = Field(default_factory=lambda: int(time.time()))


class UserSubscriptionsTable:
    def get_subscription_by_user_id(self, user_id: str) -> Optional[UserSubscriptionModel]:
        from open_webui.models.users import User

        try:
            with get_db() as db:
                sub = (
                    db.query(UserSubscription)
                    .filter(
                        UserSubscription.user_id == user_id,
                        UserSubscription.user_id.in_(sa.select(User.id)),
                    )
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
        reset_cards_per_period: Optional[int] = None,
    ) -> Optional[UserSubscriptionModel]:
        """Insert or update the user's subscription row.

        ``reset_cards_per_period=None`` keeps the stored value (0 for a new
        row); ``reset_cards_granted_at`` is never touched here.
        """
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
                    "reset_cards_per_period": max(0, int(reset_cards_per_period or 0)),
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
                    if reset_cards_per_period is not None:
                        update_set["reset_cards_per_period"] = values["reset_cards_per_period"]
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
                    fallback_values = {
                        **values,
                        "id": existing.id,
                        "created_at": existing.created_at,
                    }
                    if reset_cards_per_period is None:
                        fallback_values.pop("reset_cards_per_period")
                    db.query(UserSubscription).filter(
                        UserSubscription.user_id == user_id
                    ).update(
                        fallback_values,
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
        from open_webui.models.users import User

        try:
            with get_db() as db:
                q = db.query(UserSubscription).filter(
                    UserSubscription.user_id == user_id,
                    UserSubscription.user_id.in_(sa.select(User.id)),
                )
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

    def set_reset_cards_per_period(self, user_id: str, count: int) -> bool:
        """Change the automatic grant. Only the count changes; the cycle stays."""
        try:
            with get_db() as db:
                result = (
                    db.query(UserSubscription)
                    .filter(UserSubscription.user_id == user_id)
                    .update(
                        {
                            "reset_cards_per_period": max(0, int(count)),
                            "updated_at": int(time.time()),
                        },
                        synchronize_session=False,
                    )
                )
                db.commit()
                return result > 0
        except Exception as e:
            logger.exception("[set_reset_cards_per_period] failed for user_id=%s: %s", user_id, e)
            raise

    def clear_reset_cards_claim(self, user_id: str) -> None:
        with get_db() as db:
            db.query(UserSubscription).filter(UserSubscription.user_id == user_id).update(
                {"reset_cards_granted_at": None}, synchronize_session=False
            )
            db.commit()

    def claim_period_reset_cards(
        self,
        user_id: str,
        period_start_at: int,
        *,
        active_after: Optional[int] = None,
    ) -> Optional[dict]:
        """Claim this period's cards exactly once and set the counter to N.

        In one transaction: move ``reset_cards_granted_at`` forward to the
        period start (concurrent workers race on this conditional UPDATE; the
        loser matches no row) and set ``credit.reset_cards`` to
        ``reset_cards_per_period``. The new period replaces whatever was left,
        including cards an admin added, so every card lives exactly one
        period. Returns ``None`` when the period was already claimed,
        otherwise ``{"count", "replaced"}``. The subscription cycle is not
        changed.
        """
        from open_webui.models.credits import Credit, Credits
        from open_webui.models.users import User

        period_start_at = int(period_start_at)
        Credits.init_credit_by_user_id(user_id=user_id)
        try:
            with get_db() as db:
                conditions = [
                    UserSubscription.user_id == user_id,
                    UserSubscription.user_id.in_(sa.select(User.id)),
                    sa.or_(
                        UserSubscription.reset_cards_granted_at.is_(None),
                        UserSubscription.reset_cards_granted_at < period_start_at,
                    ),
                ]
                if active_after is not None:
                    conditions.append(UserSubscription.ends_at > int(active_after))
                count = db.execute(
                    sa.update(UserSubscription)
                    .where(*conditions)
                    .values(reset_cards_granted_at=period_start_at)
                    .returning(UserSubscription.reset_cards_per_period)
                    .execution_options(synchronize_session=False)
                ).scalar_one_or_none()
                if count is None:
                    db.rollback()
                    return None
                count = max(0, int(count or 0))
                before = db.execute(
                    sa.select(Credit.reset_cards).where(Credit.user_id == user_id).with_for_update()
                ).scalar_one_or_none()
                db.execute(
                    sa.update(Credit)
                    .where(Credit.user_id == user_id)
                    .values(reset_cards=count)
                    .execution_options(synchronize_session=False)
                )
                db.commit()
                return {"count": count, "replaced": int(before or 0)}
        except Exception as e:
            logger.exception("[claim_period_reset_cards] failed for user_id=%s: %s", user_id, e)
            raise

    def set_end_date(
        self,
        user_id: str,
        *,
        ends_at: int,
        anchor_at: int,
        period_start_at: int,
        now: int,
        balance_reset_credit: Optional[Decimal] = None,
    ) -> Optional[UserSubscriptionModel]:
        """Move an active subscription's end and re-anchor its schedule.

        One UPDATE sets ``ends_at`` and the anchor and moves both claim
        markers to ``period_start_at`` unless they already cover it, so
        neither the balance reset nor the card grant runs for the period
        the edit lands in. A marker beyond ``now`` belonged to a future
        anchor of the old schedule (trial -> paid) and is replaced. Credit and
        cards are not touched. Returns ``None`` when the subscription is no
        longer active.
        """
        ps = int(period_start_at)
        now = int(now)

        def covered(column):
            return sa.case(
                (column.is_(None), ps),
                (column < ps, ps),
                (column > now, ps),
                else_=column,
            )

        values = {
            "ends_at": int(ends_at),
            "balance_reset_anchor_at": int(anchor_at),
            "balance_reset_last_at": covered(UserSubscription.balance_reset_last_at),
            "reset_cards_granted_at": covered(UserSubscription.reset_cards_granted_at),
            "updated_at": int(time.time()),
        }
        if balance_reset_credit is not None:
            values["balance_reset_credit"] = balance_reset_credit
        with get_db() as db:
            result = db.execute(
                sa.update(UserSubscription)
                .where(UserSubscription.user_id == user_id, UserSubscription.ends_at > now)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            if not result.rowcount:
                db.rollback()
                return None
            db.commit()
        return self.get_subscription_by_user_id(user_id=user_id)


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
    def claim_low_balance_notice(self, user_id: str, now: int) -> bool:
        from open_webui.models.credits import Credit
        from open_webui.utils.subscription_schedule import get_balance_reset_info

        with get_db() as db:
            row = (db.query(UserSubscription, Credit.credit)
                   .join(Credit, Credit.user_id == UserSubscription.user_id)
                   .filter(UserSubscription.user_id == user_id, UserSubscription.starts_at <= now,
                           UserSubscription.ends_at > now).first())
            if not row or row.credit is None:
                return False
            sub, balance = row
            period = get_balance_reset_info(sub, now)
            if not period or balance >= period["reset_credit"] / 10:
                return False
            start = period["period_start_at"]
            if sub.balance_reset_last_at is not None and sub.balance_reset_last_at < start <= now:
                return False  # Rollover has not yet applied this period’s balance.
            identity = uuid.uuid5(uuid.NAMESPACE_URL, f"wanglab:low-balance:{user_id}:{start}").hex
            insert = {"sqlite": sqlite_insert, "postgresql": pg_insert}[db.get_bind().dialect.name]
            stmt = insert(SubscriptionEvent).values(id=identity, user_id=user_id, action="low_balance_notice",
                                                    created_at=now)
            claimed = db.execute(stmt.on_conflict_do_nothing(index_elements=["id"])).rowcount
            db.commit()
            return claimed == 1

    def _apply_event_filters(
        self,
        query,
        *,
        user_ids: Optional[list[str]] = None,
        note_query: Optional[str] = None,
        action: Optional[str] = None,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ):
        from open_webui.models.users import User

        query = query.filter(SubscriptionEvent.user_id.in_(sa.select(User.id)),
                             SubscriptionEvent.action != "low_balance_notice")
        if user_ids is not None and note_query:
            query = query.filter(sa.or_(
                SubscriptionEvent.user_id.in_(user_ids),
                SubscriptionEvent.note.ilike(f"%{note_query}%"),
            ))
        elif user_ids is not None:
            query = query.filter(SubscriptionEvent.user_id.in_(user_ids))
        elif note_query:
            query = query.filter(SubscriptionEvent.note.ilike(f"%{note_query}%"))
        if action:
            query = query.filter(SubscriptionEvent.action == action)
        if start_time is not None:
            query = query.filter(SubscriptionEvent.created_at >= int(start_time))
        if end_time is not None:
            query = query.filter(SubscriptionEvent.created_at <= int(end_time))
        return query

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
                    self._apply_event_filters(db.query(SubscriptionEvent), user_ids=[user_id])
                    .order_by(SubscriptionEvent.created_at.desc(), SubscriptionEvent.id.desc())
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
                query = self._apply_event_filters(
                    db.query(SubscriptionEvent), user_ids=user_ids, note_query=note_query,
                    action=action, start_time=start_time, end_time=end_time,
                )

                rows = (
                    query.order_by(SubscriptionEvent.created_at.desc(), SubscriptionEvent.id.desc())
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
                query = self._apply_event_filters(
                    db.query(SubscriptionEvent), user_ids=user_ids, note_query=note_query,
                    action=action, start_time=start_time, end_time=end_time,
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
                query = self._apply_event_filters(
                    db.query(SubscriptionEvent), user_ids=user_ids,
                    start_time=start_time, end_time=end_time,
                )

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


class SubscriptionAdminOperation(Base):
    __tablename__ = "subscription_admin_operation"

    id = Column(String, primary_key=True)
    user_id = Column(String, nullable=False)
    request_id = Column(String, nullable=False)
    fingerprint = Column(String, nullable=False)
    result = Column(JSON, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    __table_args__ = (
        sa.UniqueConstraint("user_id", "request_id", name="uq_subscription_admin_operation"),
    )


class SubscriptionAdminOperationsTable:
    """Wallet/subscription writes and their immutable retry receipt commit together."""

    def _receipt(self, db, user_id, request_id, fingerprint):
        row = db.query(SubscriptionAdminOperation).filter_by(
            user_id=user_id, request_id=request_id
        ).first()
        if row and row.fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail={
                "code": "request_id_reused", "message": "Request ID was used with different values."
            })
        return row.result if row else None

    def get_result(self, user_id, request_id, fingerprint):
        with get_db() as db:
            return self._receipt(db, user_id, request_id, fingerprint)

    def _lock_wallet(self, db, user_id, now):
        from open_webui.models.credits import Credit
        from open_webui.models.users import User

        # Acquire a write lock before reading on SQLite, too. It serializes
        # idempotent admin requests for this user before receipt lookup.
        exists = db.execute(sa.update(User).where(User.id == user_id).values(id=User.id)).rowcount
        if not exists:
            raise HTTPException(status_code=404, detail="User not found")
        # Match the worker's subscription -> wallet lock order.
        db.query(UserSubscription).filter_by(user_id=user_id).with_for_update().first()
        wallet = db.query(Credit).filter_by(user_id=user_id).with_for_update().first()
        if wallet is None:
            wallet = Credit(id=uuid.uuid4().hex, user_id=user_id, credit=Decimal("0"),
                            reset_cards=0, permanent_reset_cards=0, created_at=now, updated_at=now)
            db.add(wallet)
            db.flush()
        return wallet

    def _save(self, db, user_id, request_id, fingerprint, result, now):
        db.add(SubscriptionAdminOperation(
            id=uuid.uuid4().hex, user_id=user_id, request_id=request_id,
            fingerprint=fingerprint, result=result, created_at=now,
        ))
        db.commit()
        return result

    def apply_subscription(self, *, user_id, values, previous, new_period, permanent_cards,
                           request_id, fingerprint, admin_id, now, action, note=None, event_extra=None):
        from open_webui.models.credits import CreditLog, CreditLogModel
        from open_webui.utils.subscription_schedule import get_balance_reset_info

        with get_db() as db:
            wallet = self._lock_wallet(db, user_id, now)
            replay = self._receipt(db, user_id, request_id, fingerprint)
            if replay is not None:
                return replay
            row = db.query(UserSubscription).filter_by(user_id=user_id).with_for_update().first()
            before = UserSubscriptionModel.model_validate(row).model_dump(mode="json") if row else None
            if before != previous:
                raise HTTPException(status_code=409, detail={
                    "code": "subscription_changed", "message": "Subscription changed; refresh and retry."
                })
            if row is None:
                row = UserSubscription(id=uuid.uuid4().hex, user_id=user_id, created_at=now,
                                       reset_cards_granted_at=None, reset_cards_per_period=0)
                db.add(row)
            for key, value in values.items():
                setattr(row, key, value)
            row.updated_at = now
            db.flush()
            sub = UserSubscriptionModel.model_validate(row)
            info = get_balance_reset_info(sub, now) or {}
            ps = int(info.get("period_start_at") or 0)
            if new_period and ps > 0:
                quota = Decimal(info.get("reset_credit") or 0)
                if quota > 0:
                    wallet.credit = quota
                    row.balance_reset_last_at = ps
                    db.add(CreditLog(**CreditLogModel(user_id=user_id, credit=quota, detail={
                        "desc": "subscription: subscription_applied",
                        "api_params": {"reason": "subscription_applied", "plan": row.plan,
                                       "period_start_at": ps, "reset_credit": str(quota)},
                    }, created_at=now).model_dump()))
                # A deliberate new period replaces periodic cards even if
                # its boundary happens to match the previous period's key.
                old_period = int(wallet.reset_cards or 0)
                wallet.reset_cards = int(row.reset_cards_per_period or 0)
                row.reset_cards_granted_at = ps
                if old_period or wallet.reset_cards:
                    event = SubscriptionEventModel(user_id=user_id, admin_id=admin_id,
                        action="reset_cards_granted", old={"reset_cards": old_period},
                        new={"reset_cards": wallet.reset_cards, "count": wallet.reset_cards,
                             "source": "subscription_applied", "period_start_at": ps,
                             "card_type": "period"}, created_at=now)
                    db.add(SubscriptionEvent(**event.model_dump()))
            permanent_before = int(wallet.permanent_reset_cards or 0)
            wallet.permanent_reset_cards = permanent_before + permanent_cards
            wallet.updated_at = now
            db.flush()
            after = UserSubscriptionModel.model_validate(row).model_dump(mode="json")
            audit_before = before
            audit_after = after
            if action == "end_date_set":
                def schedule_fields(data):
                    if data is None:
                        return None
                    model = UserSubscriptionModel.model_validate(data)
                    reset_info = get_balance_reset_info(model, now) or {}
                    return {**data, "anchor_at": model.balance_reset_anchor_at,
                            "next_reset_at": reset_info.get("next_reset_at")}
                audit_before = schedule_fields(before)
                audit_after = schedule_fields(after)
            event = SubscriptionEventModel(user_id=user_id, admin_id=admin_id, action=action,
                old=audit_before, new={**audit_after, "permanent_reset_cards_before": permanent_before,
                               "permanent_reset_cards": wallet.permanent_reset_cards,
                               "permanent_reset_cards_granted": permanent_cards,
                               "operation_id": request_id, **(event_extra or {})}, note=note, created_at=now)
            db.add(SubscriptionEvent(**event.model_dump()))
            return self._save(db, user_id, request_id, fingerprint,
                              {"subscription": after}, now)

    def adjust(self, *, user_id, credit_delta, permanent_delta, period_delta, expected_credit,
               expected_permanent, expected_period, request_id, fingerprint, admin_id, now, note=None):
        from open_webui.models.credits import Credit, CreditLog, CreditLogModel

        with get_db() as db:
            wallet = self._lock_wallet(db, user_id, now)
            replay = self._receipt(db, user_id, request_id, fingerprint)
            if replay is not None:
                return {**replay, "replayed": True}
            sub = db.query(UserSubscription).filter_by(user_id=user_id).with_for_update().first()
            if period_delta and (sub is None or not sub.starts_at <= now < sub.ends_at):
                raise HTTPException(status_code=400, detail="Periodic cards require an active subscription.")
            before_credit = Decimal(wallet.credit or 0)
            before_permanent = int(wallet.permanent_reset_cards or 0)
            before_period = int(wallet.reset_cards or 0)
            changed = ((expected_credit is not None and before_credit != expected_credit)
                       or (expected_permanent is not None and before_permanent != expected_permanent)
                       or (expected_period is not None and before_period != expected_period))
            if changed:
                raise HTTPException(status_code=409, detail={"code": "balance_changed",
                    "message": "Balance changed; refresh and confirm again.", "credit": str(before_credit),
                    "permanent_reset_cards": before_permanent, "period_reset_cards": before_period})
            after_credit = before_credit + credit_delta
            after_permanent = before_permanent + permanent_delta
            after_period = before_period + period_delta
            if after_permanent < 0 or after_period < 0 or abs(after_credit) >= Decimal("1e12"):
                raise HTTPException(status_code=400, detail="Adjustment exceeds the available balance or limit.")
            # Retain the predicates in the write: usage/worker writes do not
            # acquire the admin lock, and SQLite ignores SELECT FOR UPDATE.
            changed_rows = db.execute(sa.update(Credit).where(
                Credit.user_id == user_id, sa.func.coalesce(Credit.credit, 0) == before_credit,
                Credit.reset_cards == before_period, Credit.permanent_reset_cards == before_permanent,
            ).values(credit=sa.func.coalesce(Credit.credit, 0) + credit_delta, reset_cards=Credit.reset_cards + period_delta,
                     permanent_reset_cards=Credit.permanent_reset_cards + permanent_delta,
                     updated_at=now).execution_options(synchronize_session=False)).rowcount
            if not changed_rows:
                raise HTTPException(status_code=409, detail={"code": "balance_changed",
                    "message": "Balance changed; refresh and confirm again."})
            adjustment = {
                "credit_before": str(before_credit), "credit_after": str(after_credit),
                "credit_delta": str(credit_delta),
                "permanent_reset_cards_before": before_permanent,
                "permanent_reset_cards_after": after_permanent,
                "permanent_reset_cards_delta": permanent_delta,
                "period_reset_cards_before": before_period, "period_reset_cards_after": after_period,
                "period_reset_cards_delta": period_delta,
            }
            if credit_delta:
                db.add(CreditLog(**CreditLogModel(user_id=user_id, credit=after_credit, detail={
                    "desc": note or "subscription: admin balance adjustment",
                    "api_params": {"reason": "subscription_admin_adjustment", "admin_id": admin_id,
                                   "request_id": request_id, **adjustment},
                }, created_at=now).model_dump()))
            event = SubscriptionEventModel(user_id=user_id, admin_id=admin_id,
                action="balance_adjusted", old={"credit": str(before_credit), "reset_cards": before_period,
                                                "period_reset_cards": before_period,
                                                "permanent_reset_cards": before_permanent},
                new={**adjustment, "credit": str(after_credit), "period_reset_cards": after_period,
                     "permanent_reset_cards": after_permanent, "request_id": request_id}, note=note, created_at=now)
            db.add(SubscriptionEvent(**event.model_dump()))
            return self._save(db, user_id, request_id, fingerprint,
                              {"adjustment": adjustment, "replayed": False}, now)


SubscriptionAdminOperations = SubscriptionAdminOperationsTable()



####################
# Reset cards (periodic and subscription balances on the wallet row)
####################


class ResetCardsTable:
    """``credit.reset_cards`` remains the legacy periodic card balance.

    Period starts set the counter (``claim_period_reset_cards``); admins add
    to it. ``permanent_reset_cards`` is the separate subscription card
    balance, retained across cycles and held while inactive. A use spends
    periodic cards first. None of these touch the subscription cycle.
    """

    def get(self, user_id: str) -> int:
        from open_webui.models.credits import Credit

        try:
            with get_db() as db:
                value = db.query(Credit.reset_cards).filter(Credit.user_id == user_id).scalar()
                return int(value or 0)
        except Exception as e:
            logger.exception("[reset_cards.get] failed for user_id=%s: %s", user_id, e)
            return 0

    def get_balances(self, user_id: str) -> dict:
        from open_webui.models.credits import Credit

        with get_db() as db:
            row = db.query(Credit.reset_cards, Credit.permanent_reset_cards).filter_by(user_id=user_id).first()
            return {"period_reset_cards": int(row.reset_cards or 0) if row else 0,
                    "permanent_reset_cards": int(row.permanent_reset_cards or 0) if row else 0}

    def add(self, user_ids: list[str], count: int) -> dict[str, int]:
        """Add ``count`` cards to each user in one transaction; returns the new totals."""
        from open_webui.models.credits import Credit, Credits

        user_ids = list(dict.fromkeys(user_ids))
        if not user_ids or int(count) <= 0:
            return {}
        for user_id in user_ids:
            Credits.init_credit_by_user_id(user_id=user_id)
        now = int(time.time())
        with get_db() as db:
            db.execute(
                sa.update(Credit)
                .where(Credit.user_id.in_(user_ids))
                .values(reset_cards=Credit.reset_cards + int(count), updated_at=now)
                .execution_options(synchronize_session=False)
            )
            totals = dict(
                db.query(Credit.user_id, Credit.reset_cards).filter(Credit.user_id.in_(user_ids)).all()
            )
            db.commit()
        return {user_id: int(totals.get(user_id) or 0) for user_id in user_ids}

    def set_count(self, user_id: str, count: int, *, admin_id: Optional[str], now: int) -> bool:
        """Set the current balance and its audit event in one wallet transaction."""
        from open_webui.models.credits import Credit, Credits

        if not 0 <= count <= 1000:
            raise ValueError("Invalid reset card count")
        Credits.init_credit_by_user_id(user_id=user_id)
        with get_db() as db:
            sub = db.query(UserSubscription).filter(UserSubscription.user_id == user_id).with_for_update().first()
            if sub is None or sub.ends_at <= now:
                return False
            wallet = db.query(Credit).filter(Credit.user_id == user_id).with_for_update().one()
            before = int(wallet.reset_cards or 0)
            wallet.reset_cards = count
            wallet.updated_at = now
            event = SubscriptionEventModel(
                user_id=user_id, admin_id=admin_id, action="reset_cards_set",
                old={"reset_cards": before}, new={"reset_cards": count},
            )
            db.add(SubscriptionEvent(**event.model_dump()))
            db.commit()
        return True

    def clear(self, user_id: str) -> int:
        """Zero the counter (subscription ended); returns the cards it held."""
        from open_webui.models.credits import Credit

        with get_db() as db:
            held = db.execute(
                sa.select(Credit.reset_cards).where(Credit.user_id == user_id).with_for_update()
            ).scalar_one_or_none()
            if held:
                db.execute(
                    sa.update(Credit)
                    .where(Credit.user_id == user_id)
                    .values(reset_cards=0)
                    .execution_options(synchronize_session=False)
                )
            db.commit()
        return int(held or 0)

    def use_card(self, user_id: str, quota: Decimal, detail, *, subscription=None, now=None) -> dict:
        """Spend one card to restore ``quota``.

        The wallet row is locked (``SELECT ... FOR UPDATE`` on PostgreSQL;
        SQLite serializes writers) and the single guarded UPDATE repeats both
        preconditions (a card left, balance below the quota), so concurrent
        clicks spend at most one card per restore. The ledger entry commits
        in the same transaction.

        Returns ``{"status": "ok" | "no_card" | "full" | "missing", ...}``.
        """
        from open_webui.models.credits import Credit, CreditLog, CreditLogModel, Credits

        quota = Decimal(quota)
        Credits.init_credit_by_user_id(user_id=user_id)
        balance = sa.func.coalesce(Credit.credit, 0)
        with get_db() as db:
            if subscription is not None:
                current = db.query(UserSubscription).filter_by(user_id=user_id).with_for_update().first()
                if (current is None or not current.starts_at <= now < current.ends_at or
                    UserSubscriptionModel.model_validate(current).model_dump(mode="json") !=
                    subscription.model_dump(mode="json")):
                    return {"status": "subscription_changed"}
            wallet = (
                db.query(Credit.credit, Credit.reset_cards, Credit.permanent_reset_cards)
                .filter(Credit.user_id == user_id)
                .with_for_update()
                .first()
            )
            if wallet is None:
                db.rollback()
                return {"status": "missing"}
            credit_before = Decimal(wallet.credit or 0)
            period_before = int(wallet.reset_cards or 0)
            permanent_before = int(wallet.permanent_reset_cards or 0)
            cards_before = period_before + permanent_before
            if cards_before <= 0:
                db.rollback()
                return {"status": "no_card", "credit": credit_before}
            if credit_before >= quota:
                db.rollback()
                return {"status": "full", "credit": credit_before}

            subscription_guard = sa.true()
            if subscription is not None:
                subscription_guard = sa.exists(sa.select(UserSubscription.id).where(
                    UserSubscription.user_id == user_id,
                    UserSubscription.starts_at <= now, UserSubscription.ends_at > now,
                    *[getattr(UserSubscription, key) == value for key, value in
                      subscription.model_dump(exclude={"id", "user_id"}).items()],
                ))
            spent = db.execute(
                sa.update(Credit)
                .where(Credit.user_id == user_id,
                       Credit.reset_cards == period_before,
                       Credit.permanent_reset_cards == permanent_before,
                       balance == credit_before, subscription_guard,
                       Credit.reset_cards + Credit.permanent_reset_cards > 0, balance < quota)
                .values(
                    credit=quota,
                    reset_cards=sa.case((Credit.reset_cards > 0, Credit.reset_cards - 1),
                                        else_=Credit.reset_cards),
                    permanent_reset_cards=sa.case((Credit.reset_cards > 0, Credit.permanent_reset_cards),
                                                  else_=Credit.permanent_reset_cards - 1),
                    updated_at=int(time.time()),
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            if not spent:
                # Another request spent the card or filled the balance first.
                db.rollback()
                if subscription is not None:
                    return {"status": "subscription_changed"}
                return {"status": "no_card" if sum(self.get_balances(user_id).values()) <= 0 else "full"}

            remaining = int(
                db.query(Credit.reset_cards + Credit.permanent_reset_cards).filter(Credit.user_id == user_id).scalar() or 0
            )
            log_detail = detail.model_dump()
            log_detail["api_params"] = {
                **(log_detail.get("api_params") or {}),
                "credit_before": str(credit_before),
                "reset_cards_before": cards_before,
                "reset_cards_after": remaining,
                "card_type": "period" if period_before > 0 else "permanent",
                "period_reset_cards_before": period_before,
                "permanent_reset_cards_before": permanent_before,
            }
            db.add(CreditLog(**CreditLogModel(
                user_id=user_id, credit=quota, detail=log_detail, created_at=int(time.time()),
            ).model_dump()))
            params = log_detail["api_params"]
            event = SubscriptionEventModel(user_id=user_id, action="reset_card_used",
                old={"credit": str(credit_before), "reset_cards": cards_before,
                     "period_reset_cards": period_before, "permanent_reset_cards": permanent_before},
                new={"credit": str(quota), "reset_cards": remaining,
                     "period_reset_cards": period_before - int(period_before > 0),
                     "permanent_reset_cards": permanent_before - int(period_before <= 0),
                     "card_type": params["card_type"], "plan": params.get("plan"),
                     "expires_at": params.get("expires_at") if period_before > 0 else None,
                     "period_start_at": params.get("period_start_at"),
                     "next_reset_at": params.get("next_reset_at")})
            db.add(SubscriptionEvent(**event.model_dump()))
            db.commit()
        return {
            "status": "ok",
            "credit_before": credit_before,
            "credit": quota,
            "reset_cards_before": cards_before,
            "reset_cards": remaining,
        }


ResetCards = ResetCardsTable()
