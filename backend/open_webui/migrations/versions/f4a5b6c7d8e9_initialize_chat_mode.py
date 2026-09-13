"""Initialize user default modes to Chat without changing existing sessions.

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
"""

from alembic import op
import sqlalchemy as sa

revision = "f4a5b6c7d8e9"
down_revision = "e3f4a5b6c7d8"
branch_labels = None
depends_on = None


def upgrade():
    users = sa.table("user", sa.column("id", sa.String()), sa.column("settings", sa.JSON()))
    connection = op.get_bind()
    for row in connection.execute(sa.select(users.c.id, users.c.settings)).mappings().all():
        settings = dict(row["settings"]) if isinstance(row["settings"], dict) else {}
        wangh = dict(settings["wangh"]) if isinstance(settings.get("wangh"), dict) else {}
        modes = dict(wangh["agent_modes"]) if isinstance(wangh.get("agent_modes"), dict) else {}
        modes["default"] = "minimal"
        wangh["agent_modes"] = modes
        settings["wangh"] = wangh
        connection.execute(users.update().where(users.c.id == row["id"]).values(settings=settings))


def downgrade():
    # Preferences chosen after the release must survive a schema rollback.
    pass
