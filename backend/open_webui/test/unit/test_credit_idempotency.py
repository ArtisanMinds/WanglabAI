from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from open_webui.models import credits as credit_models
from open_webui.models.credits import (
    AddCreditForm,
    Credit,
    CreditLog,
    CreditsTable,
    SetCreditFormDetail,
)


def test_keyed_credit_mutation_is_applied_once(monkeypatch):
    engine = create_engine("sqlite://")
    Credit.__table__.create(engine)
    CreditLog.__table__.create(engine)
    with Session(engine) as session:
        session.add(
            Credit(
                id="credit-a",
                user_id="user-a",
                credit=Decimal("10"),
                created_at=1,
                updated_at=1,
            )
        )
        session.commit()

    @contextmanager
    def test_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(credit_models, "get_db", test_db)
    credits = CreditsTable()
    form = AddCreditForm(
        user_id="user-a",
        amount=Decimal("-0.465976"),
        idempotency_key="agent-relay:run-a:req-a",
        detail=SetCreditFormDetail(
            usage={"total_price": 0.465976, "price_source": "new_api"}
        ),
    )

    first, first_created = credits.add_credit_by_user_id_once(form)
    duplicate, duplicate_created = credits.add_credit_by_user_id_once(form)

    assert first_created is True
    assert duplicate_created is False
    assert first.credit == Decimal("9.534024")
    assert duplicate.credit == Decimal("9.534024")
    with Session(engine) as session:
        assert session.query(CreditLog).count() == 1
        log = session.query(CreditLog).one()
        assert log.idempotency_key == "agent-relay:run-a:req-a"


def test_unkeyed_credit_mutations_keep_existing_additive_semantics(monkeypatch):
    engine = create_engine("sqlite://")
    Credit.__table__.create(engine)
    CreditLog.__table__.create(engine)
    with Session(engine) as session:
        session.add(
            Credit(
                id="credit-a",
                user_id="user-a",
                credit=Decimal("2"),
                created_at=1,
                updated_at=1,
            )
        )
        session.commit()

    @contextmanager
    def test_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(credit_models, "get_db", test_db)
    credits = CreditsTable()
    form = AddCreditForm(
        user_id="user-a",
        amount=Decimal("1"),
        detail=SetCreditFormDetail(desc="admin adjustment"),
    )

    first, first_created = credits.add_credit_by_user_id_once(form)
    second, second_created = credits.add_credit_by_user_id_once(form)

    assert first_created is True
    assert second_created is True
    assert first.credit == Decimal("3")
    assert second.credit == Decimal("4")
    with Session(engine) as session:
        assert session.query(CreditLog).count() == 2
