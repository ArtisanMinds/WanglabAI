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
    case,
    cast,
    event,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import JSONB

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
    """One row per settled charge, independent of mutable conversation history."""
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
            upstream_cost * multiplier,
        ),
        else_=reported_cost,
    )
    model = CreditLog.summary["api_params"]["model"]
    model_id = func.nullif(model["id"].as_string(), "")
    aliases = {key: value for key, value in (model_aliases or {}).items() if key != value}
    canonical_model_id = case(aliases, value=model_id, else_=model_id) if aliases else model_id
    query = select(
        CreditLog.id,
        CreditLog.user_id,
        CreditLog.created_at,
        canonical_model_id.label("model_id"),
        _display_model_name(model).label("model_name"),
        input_tokens.label("input_tokens"),
        output_tokens.label("output_tokens"),
        total_tokens.label("total_tokens"),
        cost.label("total_cost"),
    ).where(cost >= 0, model_id.isnot(None), CreditLog.user_id.in_(select(User.id)))
    if start_time is not None:
        query = query.where(CreditLog.created_at >= start_time)
    if end_time is not None:
        query = query.where(CreditLog.created_at < end_time)
    if user_ids is not None:
        query = query.where(CreditLog.user_id.in_(user_ids))
    if group_id is not None:
        from open_webui.models.groups import GroupMember

        query = query.where(CreditLog.user_id.in_(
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
        credit_model = self.init_credit_by_user_id(user_id=form_data.user_id)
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
                balance = db.execute(
                    update(Credit)
                    .where(Credit.user_id == credit_model.user_id)
                    .values(credit=Credit.credit + form_data.amount, updated_at=int(time.time()))
                    .returning(Credit.credit)
                ).scalar_one()
                log = CreditLogModel(
                    user_id=form_data.user_id,
                    credit=balance,
                    detail=form_data.detail.model_dump(),
                    idempotency_key=settlement_key,
                    **(
                        {"created_at": form_data.occurred_at}
                        if form_data.occurred_at and form_data.occurred_at > 0
                        else {}
                    ),
                )
                db.add(CreditLog(**log.model_dump()))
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
    ):
        from open_webui.models.users import User

        query = query.filter(CreditLog.user_id.in_(select(User.id)))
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
        from open_webui.utils.conversation_analytics import analytics_model_catalog

        with get_db() as db:
            aliases, presentation = analytics_model_catalog(db)
            records = billing_records(
                start_time=start_time, end_time=end_time, user_ids=user_ids, model_aliases=aliases,
            )

            rows = (
                db.query(
                    records.c.model_id,
                    records.c.user_id,
                    func.max(records.c.model_name).label("model_name"),
                    func.coalesce(func.sum(records.c.total_cost), 0).label(
                        "total_credit"
                    ),
                    func.coalesce(func.sum(records.c.total_tokens), 0).label(
                        "total_tokens"
                    ),
                )
                .group_by(records.c.model_id, records.c.user_id)
                .all()
            )

            total_tokens = 0
            total_credit = Decimal("0")
            model_totals = {}
            user_totals = {}
            for row in rows:
                tokens = int(row.total_tokens or 0)
                cost = row.total_credit or Decimal("0")
                total_tokens += tokens
                total_credit += cost
                name = presentation.get(row.model_id, {}).get("name") or row.model_name or row.model_id
                model = model_totals.setdefault(row.model_id, {
                    "name": name, "total_credit": Decimal("0"), "total_tokens": 0,
                })
                model["name"] = max(model["name"], name)
                model["total_credit"] += cost
                model["total_tokens"] += tokens
                user = user_totals.setdefault(row.user_id, {
                    "user_id": row.user_id, "total_credit": Decimal("0"), "total_tokens": 0,
                })
                user["total_credit"] += cost
                user["total_tokens"] += tokens

            return {
                "total_tokens": total_tokens,
                "total_credit": float(total_credit),
                "model_cost_pie": [
                    {
                        "name": model["name"],
                        "value": float(model["total_credit"]),
                    }
                    for model in model_totals.values()
                ],
                "model_token_pie": [
                    {
                        "name": model["name"],
                        "value": model["total_tokens"],
                    }
                    for model in model_totals.values()
                ],
                "user_rows": [
                    {
                        **user,
                        "total_credit": float(user["total_credit"]),
                    }
                    for user in user_totals.values()
                ],
            }

    def count_credit_log(
        self,
        user_ids: Optional[list[str]] = None,
        text_query: Optional[str] = None,
    ) -> int:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                db.query(func.count(CreditLog.id)),
                user_ids=user_ids,
                text_query=text_query,
            )
            return query.scalar()

    def get_credit_log_by_page(
        self,
        user_ids: Optional[list[str]] = None,
        text_query: Optional[str] = None,
        offset: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> list[CreditLogSimpleModel]:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                self._list_query(db).order_by(CreditLog.created_at.desc(), CreditLog.id.desc()),
                user_ids=user_ids,
                text_query=text_query,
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
    ) -> int:
        with get_db() as db:
            query = self._apply_log_filters(
                db,
                db.query(func.count(CreditLog.id))
                .filter(CreditLog.created_at >= start_time)
                .filter(CreditLog.created_at < end_time),
                user_ids=user_ids,
                text_query=text_query,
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
