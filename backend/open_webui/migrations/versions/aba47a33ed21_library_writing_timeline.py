"""Record project changes and retain stable keys for writing revisions."""

import sqlalchemy as sa
from alembic import op

revision = "aba47a33ed21"
down_revision = "6fb30472e195"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "library_writing_change",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.String(), sa.ForeignKey("library_writing_project.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("actors", sa.JSON(), nullable=False),
        sa.Column("files", sa.JSON(), nullable=False),
        sa.Column("context", sa.JSON(), nullable=True),
    )
    op.create_index("ix_library_writing_change_timeline", "library_writing_change", ["project_id", "created_at", "id"])
    op.add_column("library_writing_revision", sa.Column("history_key", sa.String(), nullable=False, server_default=""))
    op.add_column("library_writing_revision", sa.Column("recorded", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Old workers omit the key. Keep the path prefix for legacy diffs, with a unique suffix
    # even when a path is reused after a rename.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE FUNCTION library_writing_legacy_revision_key() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                NEW.history_key := NEW.path || ':' || gen_random_uuid()::text;
                RETURN NEW;
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER library_writing_legacy_revision_key
            BEFORE INSERT ON library_writing_revision
            FOR EACH ROW WHEN (NEW.history_key = '')
            EXECUTE FUNCTION library_writing_legacy_revision_key()
        """)
    else:
        op.execute("""
            CREATE TRIGGER library_writing_legacy_revision_key
            AFTER INSERT ON library_writing_revision
            WHEN NEW.history_key = ''
            BEGIN
                UPDATE library_writing_revision
                SET history_key = NEW.path || ':' || lower(hex(randomblob(16)))
                WHERE project_id = NEW.project_id AND path = NEW.path AND revision = NEW.revision;
            END
        """)
    revisions = sa.table("library_writing_revision", sa.column("path", sa.String()), sa.column("revision", sa.Integer()),
                         sa.column("history_key", sa.String()))
    op.execute(revisions.update().where(revisions.c.history_key == "").values(
        history_key=revisions.c.path + ":" + sa.cast(revisions.c.revision, sa.String())
    ))
    op.create_index("ix_library_writing_revision_history_key", "library_writing_revision", ["project_id", "history_key"], unique=True)
    op.create_index("ix_library_writing_revision_timeline", "library_writing_revision",
                    ["project_id", "recorded", "created_at", "history_key"])


def downgrade():
    changes = sa.table("library_writing_change", sa.column("id"))
    if op.get_bind().scalar(sa.select(sa.exists().where(changes.c.id.is_not(None)))):
        raise RuntimeError("Downgrading would discard project change history")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER library_writing_legacy_revision_key ON library_writing_revision")
        op.execute("DROP FUNCTION library_writing_legacy_revision_key()")
    else:
        op.execute("DROP TRIGGER library_writing_legacy_revision_key")
    op.drop_index("ix_library_writing_revision_timeline", table_name="library_writing_revision")
    op.drop_index("ix_library_writing_revision_history_key", table_name="library_writing_revision")
    op.drop_column("library_writing_revision", "recorded")
    op.drop_column("library_writing_revision", "history_key")
    op.drop_table("library_writing_change")
