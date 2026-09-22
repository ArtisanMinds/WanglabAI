from decimal import Decimal
from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa

from open_webui.utils.credit.summary import credit_log_summary


def test_historical_billing_projection_preserves_balances_and_full_receipts():
    migration = import_module("open_webui.migrations.versions.b7c8d9e0f1a2_add_credit_log_summary")
    engine = sa.create_engine("sqlite://")
    ledger = sa.Table("credit_log", sa.MetaData(),
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("credit", sa.Numeric(24, 12)),
        sa.Column("detail", sa.JSON()),
    )
    ledger.create(engine)
    charge = {
        "desc": "stopped request",
        "api_params": {"model": {"id": "image", "name": "Image"}, "messages": ["private prompt"]},
        "usage": {"total_price": "0.000123456789", "input_tokens": 0, "output_tokens": 0,
                  "new_api_request_id": "receipt", "new_api_billing_source": "new_api"},
    }
    details = [charge, {"desc": "admin adjustment"}, None, {}]
    rows = [{"id": str(index).zfill(4), "credit": Decimal("-0.000123456789"),
             "detail": details[index % len(details)]} for index in range(503)]
    with engine.begin() as conn:
        conn.execute(ledger.insert(), rows)
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        projected = sa.Table("credit_log", sa.MetaData(), autoload_with=conn)
        migrated = conn.execute(sa.select(projected).order_by(projected.c.id)).all()
        assert len(migrated) == len(rows)
        for before, after in zip(rows, migrated):
            assert after.credit == before["credit"]
            assert after.detail == before["detail"]
            assert after.summary == credit_log_summary(before["detail"])
        assert "messages" not in migrated[0].summary["api_params"]
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        assert "summary" not in {column["name"] for column in sa.inspect(conn).get_columns("credit_log")}
