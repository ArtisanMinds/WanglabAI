from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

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
from open_webui.utils.credit.usage import CreditDeduct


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


def test_late_library_receipt_is_linked_to_job_and_charged_to_pi_once(monkeypatch):
    engine = create_engine('sqlite://')
    Credit.__table__.create(engine)
    CreditLog.__table__.create(engine)

    @contextmanager
    def test_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(credit_models, 'get_db', test_db)
    monkeypatch.setattr('open_webui.utils.credit.usage.Models.get_model_by_id', lambda _id: None)
    with test_db() as session:
        session.add(Credit(id='pi-credit', user_id='pi', credit=Decimal('10'), created_at=1, updated_at=1))
        session.commit()
    payer = SimpleNamespace(id='pi', name='Group PI')
    response = {'choices': [], 'usage': {'prompt_tokens': 4, 'completion_tokens': 2,
        'new_api_request_id': 'req-late', 'new_api_billing_source': 'new_api', 'new_api_quota': 120508}}
    for key in ('library:pi:guide-job:req-late', 'provider:req-late'):
        with CreditDeduct(payer, 'deepseek-flash', {
            'messages': [{'role': 'user', 'content': 'fixture prompt'}],
        }, False, key) as settlement:
            settlement.run(response)

    with test_db() as session:
        assert session.query(Credit).one().credit == Decimal('9.758984')
        log = session.query(CreditLog).one()
        assert log.user_id == 'pi' and log.idempotency_key == 'provider:req-late'
        assert log.detail['api_params']['library_job_id'] == 'guide-job'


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


def test_concurrent_initial_balance_cannot_corrupt_ledger_snapshot(monkeypatch):
    engine = create_engine("sqlite://")
    Credit.__table__.create(engine)
    CreditLog.__table__.create(engine)
    with Session(engine) as db:
        db.add(Credit(id="credit-a", user_id="user-a", credit=Decimal("10"), created_at=1, updated_at=1))
        db.commit()

    @contextmanager
    def test_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(credit_models, "get_db", test_db)
    credits = CreditsTable()
    stale = credits.get_credit_by_user_id("user-a")
    monkeypatch.setattr(credits, "init_credit_by_user_id", lambda **_kwargs: stale)
    for key in ("a", "b"):
        credits.add_credit_by_user_id_once(AddCreditForm(
            user_id="user-a", amount=Decimal("-1"), idempotency_key=key,
            detail=SetCreditFormDetail(usage={"total_price": 1}),
        ))
    with Session(engine) as db:
        assert db.get(Credit, "credit-a").credit == Decimal("8")
        logs = {row.idempotency_key: row.credit for row in db.query(CreditLog)}
        assert logs == {"a": Decimal("9"), "b": Decimal("8")}


def test_new_api_receipt_is_charged_once_across_run_and_adapter_keys(monkeypatch):
    engine = create_engine("sqlite://")
    Credit.__table__.create(engine)
    CreditLog.__table__.create(engine)
    with Session(engine) as db:
        db.add(Credit(id="credit-a", user_id="user-a", credit=Decimal("10"), created_at=1, updated_at=1))
        db.commit()

    @contextmanager
    def test_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(credit_models, "get_db", test_db)
    credits = CreditsTable()
    for index, key in enumerate(("agent-relay:original:req-a", "agent-relay:branch:req-a", "provider:req-a")):
        balance, created = credits.add_credit_by_user_id_once(AddCreditForm(
            user_id="user-a", amount=Decimal("-0.1"), idempotency_key=key,
            detail=SetCreditFormDetail(usage={
                "total_price": 0.1, "new_api_request_id": "req-a", "new_api_billing_source": "new_api",
            }),
        ))
        assert created is (index == 0)
        assert balance.credit == Decimal("9.9")
    with Session(engine) as db:
        assert db.query(CreditLog).count() == 1


def test_new_settlement_recognizes_pre_upgrade_run_key(monkeypatch):
    engine = create_engine("sqlite://")
    Credit.__table__.create(engine)
    CreditLog.__table__.create(engine)
    with Session(engine) as db:
        db.add(Credit(id="credit-a", user_id="user-a", credit=Decimal("9.9"), created_at=1, updated_at=1))
        db.add(CreditLog(id="old", user_id="user-a", credit=Decimal("9.9"), idempotency_key="agent-relay:run-a:req-a", detail={}, created_at=1))
        db.commit()

    @contextmanager
    def test_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(credit_models, "get_db", test_db)
    balance, created = CreditsTable().add_credit_by_user_id_once(AddCreditForm(
        user_id="user-a", amount=Decimal("-0.1"), idempotency_key="agent-relay:run-a:req-a",
        detail=SetCreditFormDetail(usage={
            "total_price": 0.1, "new_api_request_id": "req-a", "new_api_billing_source": "new_api",
        }),
    ))
    assert created is False
    assert balance.credit == Decimal("9.9")
