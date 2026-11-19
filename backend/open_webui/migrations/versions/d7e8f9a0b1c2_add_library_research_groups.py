"""Add Library research-group roles, shares, discussion and group translation settings.

Revision ID: d7e8f9a0b1c2
Revises: c5e6f7a8b9d0

Membership stays in the existing group_member table; these tables are additive.
"""

from alembic import op
import sqlalchemy as sa

revision = "d7e8f9a0b1c2"
down_revision = "c5e6f7a8b9d0"
branch_labels = None
depends_on = None


def _column(name, type_=sa.String, nullable=False, **kwargs):
    return sa.Column(name, type_(), nullable=nullable, **kwargs)


def _schema():
    # Snapshot independent of later model changes, as in c5e6f7a8b9d0.
    metadata = sa.MetaData()
    created = lambda: _column("created_at", sa.BigInteger)
    updated = lambda: _column("updated_at", sa.BigInteger)
    member = sa.Table("library_group_member", metadata, _column("id", primary_key=True), _column("group_id"),
                      _column("user_id"), _column("role"), _column("profile", sa.JSON), created(), updated(),
                      sa.UniqueConstraint("group_id", "user_id", name="uq_library_group_member"))
    share = sa.Table("library_group_share", metadata, _column("id", primary_key=True), _column("group_id"),
                     _column("user_id"), _column("paper_id"), _column("document_id"), _column("sha256"),
                     _column("title", sa.Text), _column("note", sa.Text), _column("data", sa.JSON), created(), updated(),
                     _column("revoked_at", sa.BigInteger, nullable=True))
    comment = sa.Table("library_group_comment", metadata, _column("id", primary_key=True), _column("share_id"),
                       _column("group_id"), _column("user_id"), _column("parent_id", nullable=True),
                       _column("page_index", sa.Integer, nullable=True), _column("anchor", sa.JSON, nullable=True),
                       _column("content", sa.Text), created(), updated(),
                       _column("deleted_at", sa.BigInteger, nullable=True))
    sa.Table("library_group_setting", metadata, _column("group_id", primary_key=True), _column("data", sa.JSON),
             updated(), _column("updated_by", nullable=True))
    sa.Index("ix_library_group_member_user", member.c.user_id)
    sa.Index("ix_library_group_share_group", share.c.group_id, share.c.revoked_at, share.c.created_at)
    sa.Index("ix_library_group_share_paper", share.c.user_id, share.c.paper_id)
    sa.Index("ix_library_group_comment_share", comment.c.share_id, comment.c.created_at)
    return metadata


def upgrade():
    _schema().create_all(op.get_bind(), checkfirst=True)


def downgrade():
    _schema().drop_all(op.get_bind(), checkfirst=True)
