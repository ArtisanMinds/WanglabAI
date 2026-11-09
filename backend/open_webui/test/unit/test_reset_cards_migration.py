from decimal import Decimal
from importlib import import_module
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
import sqlalchemy as sa

MIGRATION = "open_webui.migrations.versions.f1a2b3c4d5e6_add_subscription_reset_cards"


def _legacy_schema(engine):
    metadata = sa.MetaData()
    credit = sa.Table("credit", metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), unique=True, nullable=False),
        sa.Column("credit", sa.Numeric(24, 12)),
        sa.Column("updated_at", sa.BigInteger()),
        sa.Column("created_at", sa.BigInteger()),
    )
    subscription = sa.Table("user_subscription", metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), unique=True, nullable=False),
        sa.Column("plan", sa.String(), nullable=False),
        sa.Column("starts_at", sa.BigInteger(), nullable=False),
        sa.Column("ends_at", sa.BigInteger(), nullable=False),
        sa.Column("balance_reset_last_at", sa.BigInteger()),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
    )
    ledger = sa.Table("credit_log", metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False, index=True),
        sa.Column("credit", sa.Numeric(24, 12)),
        sa.Column("created_at", sa.BigInteger(), index=True),
    )
    metadata.create_all(engine)
    return credit, subscription, ledger


def test_existing_subscriptions_get_zero_cards_and_upgrade_is_idempotent():
    migration = import_module(MIGRATION)
    engine = sa.create_engine("sqlite://")
    credit, subscription, ledger = _legacy_schema(engine)
    with engine.begin() as conn:
        conn.execute(credit.insert(), [
            {"id": "c1", "user_id": "u1", "credit": Decimal("12.5"), "updated_at": 1, "created_at": 1},
            {"id": "c2", "user_id": "u2", "credit": Decimal("0"), "updated_at": 1, "created_at": 1},
        ])
        conn.execute(subscription.insert(), [{
            "id": "s1", "user_id": "u1", "plan": "subscription", "starts_at": 1, "ends_at": 9,
            "balance_reset_last_at": 5, "updated_at": 1, "created_at": 1,
        }])
        conn.execute(ledger.insert(), [{"id": "l1", "user_id": "u1", "credit": Decimal("1"), "created_at": 3}])

        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()

        inspector = sa.inspect(conn)
        # One counter on the wallet row; no lot table.
        assert "reset_card_lot" not in inspector.get_table_names()
        assert "reset_cards" in {c["name"] for c in inspector.get_columns("credit")}
        assert {"reset_cards_per_period", "reset_cards_granted_at"} <= {
            c["name"] for c in inspector.get_columns("user_subscription")
        }
        index = {i["name"]: i["column_names"] for i in inspector.get_indexes("credit_log")}
        assert index["ix_credit_log_user_created_at"] == ["user_id", "created_at"]

        wallets = conn.execute(sa.text("SELECT user_id, credit, reset_cards FROM credit ORDER BY user_id")).all()
        assert [(w.user_id, Decimal(str(w.credit)), w.reset_cards) for w in wallets] == [
            ("u1", Decimal("12.5"), 0), ("u2", Decimal("0"), 0),
        ]
        sub = conn.execute(sa.text(
            "SELECT reset_cards_per_period, reset_cards_granted_at, balance_reset_last_at FROM user_subscription"
        )).one()
        assert tuple(sub) == (0, None, 5)
        # Rows written by code unaware of the column still default to 0 per period.
        conn.execute(sa.text(
            "INSERT INTO user_subscription (id, user_id, plan, starts_at, ends_at, updated_at, created_at)"
            " VALUES ('s2', 'u2', 'trial', 1, 9, 1, 1)"
        ))
        assert conn.execute(sa.text(
            "SELECT reset_cards_per_period FROM user_subscription WHERE id = 's2'"
        )).scalar_one() == 0
        conn.execute(sa.text(
            "INSERT INTO credit (id, user_id, credit, updated_at, created_at) VALUES ('c3', 'u3', 1, 1, 1)"
        ))
        assert conn.execute(sa.text("SELECT reset_cards FROM credit WHERE id = 'c3'")).scalar_one() == 0

        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
            migration.downgrade()
        inspector = sa.inspect(conn)
        assert "reset_cards" not in {c["name"] for c in inspector.get_columns("credit")}
        assert "reset_cards_per_period" not in {c["name"] for c in inspector.get_columns("user_subscription")}
        assert "ix_credit_log_user_created_at" not in {i["name"] for i in inspector.get_indexes("credit_log")}
        assert conn.execute(sa.text("SELECT count(*) FROM credit")).scalar_one() == 3
        assert conn.execute(sa.text("SELECT count(*) FROM user_subscription")).scalar_one() == 2


def test_upgrade_tolerates_missing_tables():
    migration = import_module(MIGRATION)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.downgrade()


def test_revision_chains_onto_the_workspace_folder_migration():
    migration = import_module(MIGRATION)
    assert (migration.revision, migration.down_revision) == ("f1a2b3c4d5e6", "e0f1a2b3c4d5")
    config = Config()
    config.set_main_option("script_location", str(Path(migration.__file__).parents[1]))
    script = ScriptDirectory.from_config(config)
    revisions = {rev.revision: rev for rev in script.walk_revisions()}
    assert revisions["f1a2b3c4d5e6"].down_revision == "e0f1a2b3c4d5"
    children = [rev.revision for rev in revisions.values() if rev.down_revision == "f1a2b3c4d5e6"]
    assert children in ([], ["a2b3c4d5e6f7"])
    assert len(script.get_heads()) == 1


def test_subscription_card_migration_preserves_period_cards_and_existing_receipts():
    migration = import_module("open_webui.migrations.versions.b4d5e6f7a8b9_add_permanent_subscription_cards")
    engine = sa.create_engine("sqlite://")
    credit, _, _ = _legacy_schema(engine)
    with engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE credit ADD COLUMN reset_cards INTEGER NOT NULL DEFAULT 0"))
        conn.execute(sa.text(
            "INSERT INTO credit (id, user_id, credit, reset_cards) VALUES ('c', 'u', 12.5, 7)"))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
        assert tuple(conn.execute(sa.text(
            "SELECT credit, reset_cards, permanent_reset_cards FROM credit")).one()) == (12.5, 7, 0)
        conn.execute(sa.text(
            "UPDATE credit SET permanent_reset_cards=2 WHERE id='c'"))
        conn.execute(sa.text(
            "INSERT INTO subscription_admin_operation (id,user_id,request_id,fingerprint,result,created_at) "
            "VALUES ('o','u','r','fingerprint','{}',1)"))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        assert conn.execute(sa.text("SELECT permanent_reset_cards FROM credit")).scalar_one() == 2
        assert conn.execute(sa.text("SELECT count(*) FROM subscription_admin_operation")).scalar_one() == 1
        unique = sa.inspect(conn).get_unique_constraints("subscription_admin_operation")
        assert any(set(item["column_names"]) == {"user_id", "request_id"} for item in unique)
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
            migration.downgrade()
        assert conn.execute(sa.text("SELECT reset_cards FROM credit")).scalar_one() == 7
        assert "permanent_reset_cards" not in {c["name"] for c in sa.inspect(conn).get_columns("credit")}
    assert migration.down_revision == "a2b3c4d5e6f7"
