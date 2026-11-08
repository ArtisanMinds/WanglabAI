from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


def test_existing_default_allowances_increase_without_rewriting_custom_values():
    migration = import_module("open_webui.migrations.versions.d9e0f1a2b3c4_raise_named_workspace_quota")
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    tables = [sa.Table(name, metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("quota_bytes", sa.BigInteger(), nullable=False, server_default=str(2 * 1024**3)),
    ) for name in ("project", "agent_workspace")]
    metadata.create_all(engine)
    with engine.begin() as connection:
        for table in tables:
            connection.execute(table.insert(), [
                {"id": 1, "quota_bytes": 2 * 1024**3},
                {"id": 2, "quota_bytes": 1024**3},
                {"id": 3, "quota_bytes": 8 * 1024**3},
            ])
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        for table in tables:
            assert connection.execute(sa.select(table.c.quota_bytes).order_by(table.c.id)).scalars().all() == [
                4 * 1024**3, 1024**3, 8 * 1024**3,
            ]
        project = sa.Table("project", sa.MetaData(), autoload_with=connection)
        connection.execute(project.insert().values(id=4))
        assert connection.execute(sa.select(project.c.quota_bytes).where(project.c.id == 4)).scalar_one() == 4 * 1024**3
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        assert connection.execute(sa.select(project.c.quota_bytes).where(project.c.id == 1)).scalar_one() == 4 * 1024**3
