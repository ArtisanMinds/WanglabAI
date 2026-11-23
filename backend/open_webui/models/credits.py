import time
import uuid
from decimal import Decimal
from typing import List, Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    and_,
    case,
    cast,
    event,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

from open_webui.internal.db import Base, get_db
from open_webui.utils.credit.summary import (
    WEB_TOOL_MODEL_NAMES,
    credit_log_summary,
    credit_model_name,
)
from open_webui.utils.new_api_billing import (
    NEW_API_QUOTA_PER_UNIT,
    new_api_billed_cost,
)

LIBRARY_GUIDE_TRANSFER_PREFIX = "library-share-guide:"

####################
# User Credit DB Schema
####################


class Credit(Base):
    __tablename__ = "credit"

    id = Column(String, primary_key=True)
    user_id = Column(String, unique=True, nullable=False)
    credit = Column(Numeric(precision=24, scale=12))
    # Existing balance remains periodic: rollover replaces only this column.
    reset_cards = Column(Integer, nullable=False, default=0, server_default="0")
    permanent_reset_cards = Column(Integer, nullable=False, default=0, server_default="0")

    updated_at = Column(BigInteger)
    created_at = Column(BigInteger)


class CreditLog(Base):
    __tablename__ = "credit_log"

    id = Column(String, primary_key=True)
    user_id = Column(String, index=True, nullable=False)
    credit = Column(Numeric(precision=24, scale=12))
    detail = Column(JSON, nullable=True)
    summary = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=True)
    idempotency_key = Column(String, nullable=True)

    created_at = Column(BigInteger, index=True)

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_credit_log_user_idempotency",
        ),
        Index("ix_credit_log_user_created_at", "user_id", "created_at"),
    )


@event.listens_for(CreditLog, "before_insert")
@event.listens_for(CreditLog, "before_update")
def _project_credit_log(mapper, connection, log):
    # The projection commits atomically with its immutable settlement receipt.
    log.summary = credit_log_summary(log.detail)


def _display_model_name(model):
    return case(
        WEB_TOOL_MODEL_NAMES,
        value=model["id"].as_string(),
        else_=func.coalesce(
            func.nullif(model["name"].as_string(), ""), model["id"].as_string()
        ),
    )


def billing_records(
    *,
    start_time: Optional[int] = None,
    end_time: Optional[int] = None,
    user_ids: Optional[List[str]] = None,
    group_id: Optional[str] = None,
    model_aliases: Optional[dict[str, str]] = None,
):
    """One row per settled charge, attributed to the account that paid it."""
    from open_webui.models.users import User

    usage = CreditLog.summary["usage"]

    def tokens(key):
        return cast(usage[key].as_string(), BigInteger)

    input_tokens = func.coalesce(
        tokens("uncached_input_tokens")
        + func.coalesce(tokens("cache_read_tokens"), 0)
        + func.coalesce(tokens("cache_write_tokens"), 0),
        tokens("input_tokens"),
        tokens("prompt_tokens"),
        0,
    )
    uncached_input_tokens = func.coalesce(
        tokens("uncached_input_tokens"),
        tokens("input_tokens"),
        tokens("prompt_tokens"),
        0,
    )
    cache_read_tokens = func.coalesce(tokens("cache_read_tokens"), 0)
    cache_write_tokens = func.coalesce(tokens("cache_write_tokens"), 0)
    cache_read_unreported = case(
        (tokens("cache_read_tokens").is_(None) & (input_tokens > 0), 1), else_=0,
    )
    output_tokens = func.coalesce(tokens("output_tokens"), tokens("completion_tokens"), 0)
    # Older merged receipts retained a provider total after New API replaced
    # its input/output counts. Display the sum of the settled buckets instead.
    total_tokens = case(
        (usage["new_api_billing_source"].as_string() == "new_api", input_tokens + output_tokens),
        else_=func.coalesce(tokens("total_tokens"), input_tokens + output_tokens),
    )
    reported_cost = cast(
        usage["total_price"].as_string(), Numeric(precision=24, scale=12)
    )
    upstream_cost = (
        cast(usage["new_api_quota"].as_string(), Numeric(precision=24, scale=12))
        / NEW_API_QUOTA_PER_UNIT
    )
    # Read the multiplier captured at settlement; never reprice old receipts.
    multiplier = func.coalesce(
        cast(usage["new_api_billing_multiplier"].as_string(), Numeric(precision=24, scale=12)),
        1,
    )
    cost = case(
        (usage["web_tool_billing"]["tool"].as_string().in_(["search", "fetch"]), reported_cost),
        (
            usage["new_api_billing_source"].as_string() == "new_api",
            func.coalesce(upstream_cost * multiplier, reported_cost),
        ),
        else_=reported_cost,
    )
    model = CreditLog.summary["api_params"]["model"]
    model_id = func.nullif(model["id"].as_string(), "")
    aliases = {key: value for key, value in (model_aliases or {}).items() if key != value}
    canonical_model_id = case(aliases, value=model_id, else_=model_id) if aliases else model_id

    # The paired wallet entries stay in the credit log. The original call
    # keeps its date and tokens and is attributed to the payer.
    refund = aliased(CreditLog, name="guide_refund")
    debit = aliased(CreditLog, name="guide_payer_debit")
    refund_price = cast(refund.summary["usage"]["total_price"].as_string(), Numeric(24, 12))
    debit_price = cast(debit.summary["usage"]["total_price"].as_string(), Numeric(24, 12))
    transfer_key = f"{LIBRARY_GUIDE_TRANSFER_PREFIX}%"
    transfers = (
        select(
            refund.idempotency_key.label("key"),
            refund.user_id.label("owner_id"),
            func.min(debit.user_id).label("payer_id"),
            func.min(debit_price).label("amount"),
        )
        .join(debit, and_(
            debit.idempotency_key == refund.idempotency_key,
            debit.user_id != refund.user_id,
            debit_price == -refund_price,
        ))
        .where(refund.idempotency_key.like(transfer_key), refund_price < 0)
        .group_by(refund.idempotency_key, refund.user_id)
        .having(func.count() == 1)
        .subquery("guide_transfers")
    )
    effective_payer = func.coalesce(transfers.c.payer_id, CreditLog.user_id)
    query = select(
        CreditLog.id,
        effective_payer.label("user_id"),
        CreditLog.created_at,
        canonical_model_id.label("model_id"),
        _display_model_name(model).label("model_name"),
        input_tokens.label("input_tokens"),
        uncached_input_tokens.label("uncached_input_tokens"),
        cache_read_tokens.label("cache_read_tokens"),
        cache_write_tokens.label("cache_write_tokens"),
        cache_read_unreported.label("cache_read_unreported"),
        output_tokens.label("output_tokens"),
        total_tokens.label("total_tokens"),
        cost.label("total_cost"),
    ).outerjoin(transfers, and_(
        transfers.c.key == literal(LIBRARY_GUIDE_TRANSFER_PREFIX) + CreditLog.id,
        transfers.c.owner_id == CreditLog.user_id,
        transfers.c.amount == func.round(cast(cost, Numeric(24, 12)), 12),
        CreditLog.idempotency_key.like("provider:%"),
    )).where(
        cost >= 0,
        model_id.isnot(None),
        or_(CreditLog.idempotency_key.is_(None), ~CreditLog.idempotency_key.like(transfer_key)),
        effective_payer.in_(select(User.id)),
    )
    if start_time is not None:
        query = query.where(CreditLog.created_at >= start_time)
    if end_time is not None:
        query = query.where(CreditLog.created_at < end_time)
    if user_ids is not None:
        query = query.where(effective_payer.in_(user_ids))
    if group_id is not None:
        from open_webui.models.groups import GroupMember

        query = query.where(effective_payer.in_(
            select(GroupMember.user_id).where(GroupMember.group_id == group_id)
        ))
    return query.subquery("billing_records")


####################
# Forms
####################


class CreditModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    user_id: str
    credit: Decimal = Field(default_factory=lambda: Decimal("0"))
    updated_at: int = Field(default_factory=lambda: int(time.time()))
    created_at: int = Field(default_factory=lambda: int(time.time()))


class CreditLogModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    user_id: str
    credit: Decimal = Field(default_factory=lambda: Decimal("0"))
    detail: dict = Field(default_factory=lambda: {})
    idempotency_key: Optional[str] = None
    created_at: int = Field(default_factory=lambda: int(time.time()))


class CreditLogUsage(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="allow")
    total_price: Optional[Decimal] = None
    feature_price: Optional[Decimal] = None
    completion_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    total_tokens: Optional[int] = None

    @model_validator(mode="before")
    @classmethod
    def show_settled_new_api_cost(cls, value):
        if not isinstance(value, dict) or value.get("new_api_billing_source") != "new_api":
            return value
        billed_cost = new_api_billed_cost(value)
        if billed_cost is None:
            return value
        normalized = dict(value)
        normalized["total_price"] = billed_cost
        if "total_cost" in normalized:
            normalized["total_cost"] = billed_cost
        return normalized


class SimpleModelModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: Optional[str] = None
    name: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def show_virtual_tool_name(cls, value):
        if isinstance(value, dict) and value.get("id") in WEB_TOOL_MODEL_NAMES:
            return {**value, "name": credit_model_name(value["id"], value.get("name"))}
        return value


class CreditLogSimpleDetailAPIParams(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    model: SimpleModelModel = Field(default_factory=lambda: {})


class CreditLogSimpleDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    desc: str = Field(default_factory=lambda: "")
    api_params: CreditLogSimpleDetailAPIParams = Field(default_factory=lambda: {})
    usage: CreditLogUsage = Field(default_factory=lambda: {})


class CreditLogSimpleModel(CreditLogModel):
    model_config = ConfigDict(from_attributes=True)
    detail: CreditLogSimpleDetail
    username: Optional[str] = Field(default="")


class SetCreditFormDetail(BaseModel):
    api_path: str = Field(default="")
    api_params: dict = Field(default_factory=lambda: {})
    desc: str = Field(default="")
    usage: dict = Field(default_factory=lambda: {})


class AddCreditForm(BaseModel):
    user_id: str
    amount: Decimal
    detail: SetCreditFormDetail
    idempotency_key: Optional[str] = None
    # Seconds since the epoch at which the charged request happened. Settlement
    # can run later than the request; the usage log shows the request time.
    occurred_at: Optional[int] = None


class SetCreditForm(BaseModel):
    user_id: str
    credit: Decimal
    detail: SetCreditFormDetail


####################
# Tables
####################


class CreditsTable:
    def apply_credit_delta(self, db, form_data: AddCreditForm, settlement_key: str | None) -> CreditLog:
        """Append a balance change and its ledger entry to the caller's transaction."""
        balance = db.execute(
            update(Credit)
            .where(Credit.user_id == form_data.user_id)
            .values(credit=Credit.credit + form_data.amount, updated_at=int(time.time()))
            .returning(Credit.credit)
        ).scalar_one()
        log = CreditLog(**CreditLogModel(
            user_id=form_data.user_id,
            credit=balance,
            detail=form_data.detail.model_dump(),
            idempotency_key=settlement_key,
            **(
                {"created_at": form_data.occurred_at}
                if form_data.occurred_at and form_data.occurred_at > 0
                else {}
            ),
        ).model_dump())
        db.add(log)
        return log

    def get_settled_new_api_cost(
        self, user_id: str, request_id: str, settlement_key: Optional[str] = None
    ) -> dict:
        """Read the original charge when a receipt is finalized again."""
        from open_webui.utils.new_api_billing import authoritative_new_api_cost

        keys = {f"provider:{request_id}"}
        if settlement_key:
            keys.add(settlement_key)
        with get_db() as db:
            usage = db.query(CreditLog.detail["usage"]).filter(
                CreditLog.user_id == user_id, CreditLog.idempotency_key.in_(keys),
            ).order_by(CreditLog.created_at, CreditLog.id).limit(1).scalar()
        return authoritative_new_api_cost(usage)

    def insert_new_credit(self, user_id: str) -> Optional[CreditModel]:
        from open_webui.config import CREDIT_DEFAULT_CREDIT

        try:
            credit_model = CreditModel(
                user_id=user_id, credit=Decimal(CREDIT_DEFAULT_CREDIT.value)
            )
            with get_db() as db:
                result = Credit(**credit_model.model_dump())
                db.add(result)
                db.commit()
                db.refresh(result)
                if credit_model:
                    return credit_model
                return None
        except Exception:
            return None

    def init_credit_by_user_id(self, user_id: str) -> CreditModel:
        credit_model = self.get_credit_by_user_id(
            user_id=user_id
        ) or self.insert_new_credit(user_id=user_id)
        if credit_model is not None:
            return credit_model
        raise HTTPException(status_code=500, detail="credit initialize failed")

    def get_credit_by_user_id(self, user_id: str) -> Optional[CreditModel]:
        try:
            with get_db() as db:
                credit = db.query(Credit).filter(Credit.user_id == user_id).first()
                return CreditModel.model_validate(credit)
        except Exception:
            return None

    def list_credits_by_user_id(self, user_ids: List[str]) -> List[CreditModel]:
        try:
            with get_db() as db:
                credits = db.query(Credit).filter(Credit.user_id.in_(user_ids)).all()
                return [CreditModel.model_validate(credit) for credit in credits]
        except Exception:
            return []

    def set_credit_by_user_id(self, form_data: SetCreditForm) -> CreditModel:
        credit_model = self.init_credit_by_user_id(user_id=form_data.user_id)
        log = CreditLogModel(
            user_id=form_data.user_id,
            credit=form_data.credit,
            detail=form_data.detail.model_dump(),
        )
        with get_db() as db:
            db.add(CreditLog(**log.model_dump()))
            db.query(Credit).filter(Credit.user_id == credit_model.user_id).update(
                {"credit": form_data.credit, "updated_at": int(time.time())},
                synchronize_session=False,
            )
            db.commit()
        return self.get_credit_by_user_id(user_id=form_data.user_id)

    def add_credit_by_user_id(self, form_data: AddCreditForm) -> Optional[CreditModel]:
        credit, _created = self.add_credit_by_user_id_once(form_data)
        return credit

    def add_credit_by_user_id_once(
        self, form_data: AddCreditForm
    ) -> tuple[Optional[CreditModel], bool]:
        """Apply one credit mutation, deduplicating a keyed settlement."""
        self.init_credit_by_user_id(user_id=form_data.user_id)
        settlement_key = form_data.idempotency_key
        compatible_keys = {settlement_key} if settlement_key else set()
        usage = form_data.detail.usage
        request_id = str(usage.get("new_api_request_id") or "").strip()
        if request_id and usage.get("new_api_billing_source") == "new_api":
            # A receipt identifies a charge across runs, branches and adapters.
            # Accept the previous run-scoped key during release transitions.
            settlement_key = f"provider:{request_id}"
            compatible_keys.add(settlement_key)
            run_id = form_data.detail.api_params.get("agent_run_id")
            if run_id:
                compatible_keys.add(f"agent-relay:{run_id}:{request_id}")
        with get_db() as db:
            if settlement_key:
                existing = (
                    db.query(CreditLog)
                    .filter(
                        CreditLog.user_id == form_data.user_id,
                        CreditLog.idempotency_key.in_(compatible_keys),
                    )
                    .first()
                )
                if existing is not None:
                    current = (
                        db.query(Credit)
                        .filter(Credit.user_id == form_data.user_id)
                        .first()
                    )
                    return (
                        (
                            CreditModel.model_validate(current)
                            if current is not None
                            else None
                        ),
                        False,
                    )

            try:
                # The update serializes concurrent charges on this user's row.
                # Its returned balance belongs to this exact ledger entry.
                self.apply_credit_delta(db, form_data, settlement_key)
                db.commit()
            except IntegrityError:
                # A concurrent finalizer inserted the same settlement.  The
                # entire losing transaction, including its balance update, is
                # rolled back by the unique constraint.
                db.rollback()
                if not settlement_key or not db.query(CreditLog.id).filter(
                    CreditLog.user_id == form_data.user_id,
                    CreditLog.idempotency_key.in_(compatible_keys),
                ).first():
                    raise
                current = (
                    db.query(Credit)
                    .filter(Credit.user_id == form_data.user_id)
                    .first()
                )
                return (
                    (
                        CreditModel.model_validate(current)
                        if current is not None
                        else None
                    ),
                    False,
                )
        return self.get_credit_by_user_id(form_data.user_id), True


Credits = CreditsTable()




class CreditLogTable:
    def _list_query(self, db):
        return db.query(
            CreditLog.id, CreditLog.user_id, CreditLog.credit,
            CreditLog.summary.label("detail"), CreditLog.idempotency_key, CreditLog.created_at,
        )

    def _build_text_query_filter(self, db, text_query: Optional[str]):
        if not text_query:
            return None

        like_query = f"%{text_query}%"
        desc_expr = CreditLog.summary["desc"].as_string()
        model_id_expr = CreditLog.summary["api_params"]["model"]["id"].as_string()
        model_name_expr = CreditLog.summary["api_params"]["model"]["name"].as_string()
        display_name_expr = _display_model_name(CreditLog.summary["api_params"]["model"])

        return or_(
            desc_expr.ilike(like_query),
            model_id_expr.ilike(like_query),
            model_name_expr.ilike(like_query),
            display_name_expr.ilike(like_query),
        )

    def _apply_log_filters(
        self,
        db,
        query,
        *,
        user_ids: Optional[List[str]] = None,
        text_query: Optional[str] = None,
        exact_user_id: Optional[str] = None,
    ):
        from open_webui.models.users import User

        query = query.filter(CreditLog.user_id.in_(select(User.id)))
        if exact_user_id is not None:
            query = query.filter(CreditLog.user_id == exact_user_id)
        text_filter = self._build_text_query_filter(db, text_query)

        if user_ids and text_filter is not None:
            return query.filter(or_(CreditLog.user_id.in_(user_ids), text_filter))
        if user_ids:
            return query.filter(CreditLog.user_id.in_(user_ids))
        if text_filter is not None:
            return query.filter(text_filter)

        return query

    def get_statistics_by_time(
        self,
        start_time: int,
        end_time: int,
        user_ids: Optional[List[str]] = None,
    ) -> dict:
        from open_webui.utils.subscription_usage import build_billing_report

        with get_db() as db:
            return build_billing_report(start_time, end_time, user_ids, db=db)

    def count_credit_log(
        self,
        user_ids: Optional[list[str]] = None,
        text_query: Optional[str] = None,
        exact_user_id: Optional[str] = None,
    ) -> int:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                db.query(func.count(CreditLog.id)),
                user_ids=user_ids,
                text_query=text_query,
                exact_user_id=exact_user_id,
            )
            return query.scalar()

    def get_credit_log_by_page(
        self,
        user_ids: Optional[list[str]] = None,
        text_query: Optional[str] = None,
        exact_user_id: Optional[str] = None,
        offset: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> list[CreditLogSimpleModel]:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                self._list_query(db).order_by(CreditLog.created_at.desc(), CreditLog.id.desc()),
                user_ids=user_ids,
                text_query=text_query,
                exact_user_id=exact_user_id,
            )
            if offset:
                query = query.offset(offset)
            if limit:
                query = query.limit(limit)
            all_logs = query.all()
            return [CreditLogSimpleModel.model_validate(log) for log in all_logs]

    def get_log_by_time(
        self,
        start_time: int,
        end_time: int,
        user_ids: Optional[List[str]] = None,
        text_query: Optional[str] = None,
    ) -> list[CreditLogSimpleModel]:
        with get_db() as db:
            logs = self._apply_log_filters(
                db,
                self._list_query(db)
                .filter(CreditLog.created_at >= start_time)
                .filter(CreditLog.created_at < end_time),
                user_ids=user_ids,
                text_query=text_query,
            )
            logs = logs.order_by(CreditLog.created_at.asc())
            return [CreditLogSimpleModel.model_validate(log) for log in logs]

    def get_log_by_time_paged(
        self,
        start_time: int,
        end_time: int,
        user_ids: Optional[List[str]] = None,
        text_query: Optional[str] = None,
        exact_user_id: Optional[str] = None,
        offset: int = 0,
        limit: int = 30,
    ) -> list[CreditLogSimpleModel]:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                self._list_query(db)
                .filter(CreditLog.created_at >= start_time)
                .filter(CreditLog.created_at < end_time),
                user_ids=user_ids,
                text_query=text_query,
                exact_user_id=exact_user_id,
            )
            query = query.order_by(CreditLog.created_at.desc(), CreditLog.id.desc())
            if offset:
                query = query.offset(offset)
            if limit:
                query = query.limit(limit)
            return [CreditLogSimpleModel.model_validate(log) for log in query.all()]

    def count_credit_log_by_time(
        self,
        start_time: int,
        end_time: int,
        user_ids: Optional[List[str]] = None,
        text_query: Optional[str] = None,
        exact_user_id: Optional[str] = None,
    ) -> int:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                db.query(func.count(CreditLog.id))
                .filter(CreditLog.created_at >= start_time)
                .filter(CreditLog.created_at < end_time),
                user_ids=user_ids,
                text_query=text_query,
                exact_user_id=exact_user_id,
            )
            return query.scalar()

    def delete_log_by_timestamp(self, timestamp: int) -> int:
        try:
            with get_db() as db:
                query = db.query(CreditLog).filter(CreditLog.created_at < timestamp)
                total = query.count()
                query.delete()
                db.commit()
                return total
        except Exception as err:
            raise HTTPException(status_code=500, detail=str(err))


CreditLogs = CreditLogTable()
