"""监控词：watch_keyword + watch_hit（DR-049）。

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-02

设计依据：docs/design-briefs/DR-049.md §3。
用户监控词与公开联想命中分开存；不写 suggest_term/demand_probe，不进入公开搜索。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """创建监控词与命中表。"""
    op.create_table(
        "watch_keyword",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("normalized_keyword", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("last_hit_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint(
            "user_id", "normalized_keyword", name="uq_watch_keyword_user_normalized"
        ),
        sa.CheckConstraint("status IN ('active','disabled')", name="ck_watch_keyword_status"),
        sa.CheckConstraint("hit_count >= 0", name="ck_watch_keyword_hit_count"),
    )
    op.create_index(
        "idx_watch_keyword_status_checked",
        "watch_keyword",
        ["status", "last_checked_at"],
        postgresql_ops={"last_checked_at": "ASC NULLS FIRST"},
    )
    op.create_index(
        "idx_watch_keyword_user_created",
        "watch_keyword",
        ["user_id", "created_at"],
        postgresql_ops={"created_at": "DESC"},
    )
    op.create_table(
        "watch_hit",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "watch_id",
            sa.BigInteger(),
            sa.ForeignKey("watch_keyword.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("normalized_term", sa.Text(), nullable=False),
        sa.Column("first_seen", sa.Date(), nullable=False),
        sa.Column("last_seen", sa.Date(), nullable=False),
        sa.Column("seen_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("position", sa.SmallInteger()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("watch_id", "source", "normalized_term", name="uq_watch_hit"),
        sa.CheckConstraint("seen_count >= 1", name="ck_watch_hit_seen_count"),
        sa.CheckConstraint("position IS NULL OR position >= 1", name="ck_watch_hit_position"),
    )
    op.create_index(
        "idx_watch_hit_watch_seen",
        "watch_hit",
        ["watch_id", "last_seen"],
        postgresql_ops={"last_seen": "DESC"},
    )


def downgrade() -> None:
    """反向回滚：先删命中，再删监控词。"""
    op.drop_index("idx_watch_hit_watch_seen", table_name="watch_hit")
    op.drop_table("watch_hit")
    op.drop_index("idx_watch_keyword_user_created", table_name="watch_keyword")
    op.drop_index("idx_watch_keyword_status_checked", table_name="watch_keyword")
    op.drop_table("watch_keyword")
