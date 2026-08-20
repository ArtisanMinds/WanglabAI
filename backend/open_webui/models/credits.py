import time
import uuid
from decimal import Decimal
from typing import List, Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    cast,
    func,
    or_,
)
from sqlalchemy.exc import IntegrityError

from open_webui.internal.db import Base, get_db

####################
# User Credit DB Schema
####################


class Credit(Base):
    __tablename__ = "credit"

    id = Column(String, primary_key=True)
    user_id = Column(String, unique=True, nullable=False)
    credit = Column(Numeric(precision=24, scale=12))

    updated_at = Column(BigInteger)
    created_at = Column(BigInteger)


class CreditLog(Base):
    __tablename__ = "credit_log"

    id = Column(String, primary_key=True)
    user_id = Column(String, index=True, nullable=False)
    credit = Column(Numeric(precision=24, scale=12))
    detail = Column(JSON, nullable=True)
    idempotency_key = Column(String, nullable=True)

    created_at = Column(BigInteger, index=True)

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_credit_log_user_idempotency",
        ),
    )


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
    prompt_unit_price: Optional[Decimal] = None
    completion_unit_price: Optional[Decimal] = None
    request_unit_price: Optional[Decimal] = None
    feature_price: Optional[Decimal] = None
    completion_tokens: Optional[int] = None
    prompt_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


class SimpleModelModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: Optional[str] = None
    name: Optional[str] = None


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


class SetCreditForm(BaseModel):
    user_id: str
    credit: Decimal
    detail: SetCreditFormDetail


####################
# Tables
####################


class CreditsTable:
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
        log = CreditLogModel(
            user_id=form_data.user_id,
            credit=credit_model.credit + form_data.amount,
            detail=form_data.detail.model_dump(),
            idempotency_key=form_data.idempotency_key,
        )
        with get_db() as db:
            if form_data.idempotency_key:
                existing = (
                    db.query(CreditLog)
                    .filter(
                        CreditLog.user_id == form_data.user_id,
                        CreditLog.idempotency_key == form_data.idempotency_key,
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

            db.add(CreditLog(**log.model_dump()))
            db.query(Credit).filter(Credit.user_id == form_data.user_id).update(
                {
                    "credit": Credit.credit + form_data.amount,
                    "updated_at": int(time.time()),
                },
                synchronize_session=False,
            )
            try:
                db.commit()
            except IntegrityError:
                # A concurrent finalizer inserted the same settlement.  The
                # entire losing transaction, including its balance update, is
                # rolled back by the unique constraint.
                db.rollback()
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
    def _build_text_query_filter(self, db, text_query: Optional[str]):
        if not text_query:
            return None

        like_query = f"%{text_query}%"
        dialect = db.bind.dialect.name

        if dialect == "sqlite":
            desc_expr = cast(func.json_extract(CreditLog.detail, "$.desc"), String)
            model_id_expr = cast(
                func.json_extract(CreditLog.detail, "$.api_params.model.id"), String
            )
            model_name_expr = cast(
                func.json_extract(CreditLog.detail, "$.api_params.model.name"), String
            )
        elif dialect == "postgresql":
            desc_expr = func.json_extract_path_text(CreditLog.detail, "desc")
            model_id_expr = func.json_extract_path_text(
                CreditLog.detail, "api_params", "model", "id"
            )
            model_name_expr = func.json_extract_path_text(
                CreditLog.detail, "api_params", "model", "name"
            )
        else:
            return None

        return or_(
            desc_expr.ilike(like_query),
            model_id_expr.ilike(like_query),
            model_name_expr.ilike(like_query),
        )

    def _apply_log_filters(
        self,
        db,
        query,
        *,
        user_ids: Optional[List[str]] = None,
        text_query: Optional[str] = None,
    ):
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
        with get_db() as db:
            dialect = db.bind.dialect.name

            if dialect == "sqlite":
                total_price_expr = cast(
                    func.json_extract(CreditLog.detail, "$.usage.total_price"),
                    Numeric(precision=24, scale=12),
                )
                prompt_tokens_expr = cast(
                    func.json_extract(CreditLog.detail, "$.usage.prompt_tokens"),
                    Integer,
                )
                completion_tokens_expr = cast(
                    func.json_extract(CreditLog.detail, "$.usage.completion_tokens"),
                    Integer,
                )
                total_tokens_expr = cast(
                    func.json_extract(CreditLog.detail, "$.usage.total_tokens"),
                    Integer,
                )
                model_id_expr = func.json_extract(
                    CreditLog.detail, "$.api_params.model.id"
                )
                model_name_expr = func.nullif(
                    func.json_extract(CreditLog.detail, "$.api_params.model.name"),
                    "",
                )
            elif dialect == "postgresql":
                total_price_expr = cast(
                    func.json_extract_path_text(
                        CreditLog.detail, "usage", "total_price"
                    ),
                    Numeric(precision=24, scale=12),
                )
                prompt_tokens_expr = cast(
                    func.json_extract_path_text(
                        CreditLog.detail, "usage", "prompt_tokens"
                    ),
                    Integer,
                )
                completion_tokens_expr = cast(
                    func.json_extract_path_text(
                        CreditLog.detail, "usage", "completion_tokens"
                    ),
                    Integer,
                )
                total_tokens_expr = cast(
                    func.json_extract_path_text(
                        CreditLog.detail, "usage", "total_tokens"
                    ),
                    Integer,
                )
                model_id_expr = func.json_extract_path_text(
                    CreditLog.detail, "api_params", "model", "id"
                )
                model_name_expr = func.nullif(
                    func.json_extract_path_text(
                        CreditLog.detail, "api_params", "model", "name"
                    ),
                    "",
                )
            else:
                raise NotImplementedError(f"Unsupported dialect: {dialect}")

            effective_total_tokens_expr = func.coalesce(
                total_tokens_expr,
                func.coalesce(prompt_tokens_expr, 0)
                + func.coalesce(completion_tokens_expr, 0),
                0,
            )
            effective_model_id_expr = func.nullif(model_id_expr, "")
            effective_model_name_expr = func.coalesce(
                model_name_expr, effective_model_id_expr
            )

            filters = [
                CreditLog.created_at >= start_time,
                CreditLog.created_at < end_time,
                total_price_expr.isnot(None),
                effective_model_id_expr.isnot(None),
            ]
            if user_ids:
                filters.append(CreditLog.user_id.in_(user_ids))

            total_row = (
                db.query(
                    func.coalesce(func.sum(effective_total_tokens_expr), 0).label(
                        "total_tokens"
                    ),
                    func.coalesce(func.sum(total_price_expr), 0).label(
                        "total_credit"
                    ),
                )
                .filter(*filters)
                .one()
            )

            model_rows = (
                db.query(
                    effective_model_id_expr.label("model_id"),
                    effective_model_name_expr.label("model_name"),
                    func.coalesce(func.sum(total_price_expr), 0).label(
                        "total_credit"
                    ),
                    func.coalesce(func.sum(effective_total_tokens_expr), 0).label(
                        "total_tokens"
                    ),
                )
                .filter(*filters)
                .group_by(effective_model_id_expr, effective_model_name_expr)
                .all()
            )

            user_rows = (
                db.query(
                    CreditLog.user_id.label("user_id"),
                    func.coalesce(func.sum(total_price_expr), 0).label(
                        "total_credit"
                    ),
                    func.coalesce(func.sum(effective_total_tokens_expr), 0).label(
                        "total_tokens"
                    ),
                )
                .filter(*filters)
                .group_by(CreditLog.user_id)
                .all()
            )

            return {
                "total_tokens": int(total_row.total_tokens or 0),
                "total_credit": float(total_row.total_credit or 0),
                "model_cost_pie": [
                    {
                        "name": row.model_name or row.model_id,
                        "value": float(row.total_credit or 0),
                    }
                    for row in model_rows
                ],
                "model_token_pie": [
                    {
                        "name": row.model_name or row.model_id,
                        "value": int(row.total_tokens or 0),
                    }
                    for row in model_rows
                ],
                "user_rows": [
                    {
                        "user_id": row.user_id,
                        "total_credit": float(row.total_credit or 0),
                        "total_tokens": int(row.total_tokens or 0),
                    }
                    for row in user_rows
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
                db.query(CreditLog).order_by(CreditLog.created_at.desc()),
                user_ids=user_ids,
                text_query=text_query,
            )
            return query.count()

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
                db.query(CreditLog).order_by(CreditLog.created_at.desc()),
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
                db.query(CreditLog)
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
                db.query(CreditLog)
                .filter(CreditLog.created_at >= start_time)
                .filter(CreditLog.created_at < end_time),
                user_ids=user_ids,
                text_query=text_query,
            )
            query = query.order_by(CreditLog.created_at.desc())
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
                db.query(CreditLog)
                .filter(CreditLog.created_at >= start_time)
                .filter(CreditLog.created_at < end_time),
                user_ids=user_ids,
                text_query=text_query,
            )
            return query.count()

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
