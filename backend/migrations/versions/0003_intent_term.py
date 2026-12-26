"""搜索意图词表：新增 `intent_term` 表。

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-26

设计依据：docs/design-briefs/DR-034.md §4.1。
downgrade 只删除本迁移新增的表与索引，不动 0001/0002 的对象。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """创建意图词表、约束与索引。"""
    op.create_table(
        "intent_term",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("term_type", sa.Text(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("category.id")),
        sa.Column(
            "weight",
            sa.Numeric(4, 2),
            nullable=False,
            server_default=sa.text("1.00"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "term_type IN ('evaluative','category')",
            name="ck_intent_term_type",
        ),
        sa.CheckConstraint(
            "(term_type = 'category' AND category_id IS NOT NULL) "
            "OR (term_type = 'evaluative' AND category_id IS NULL)",
            name="ck_intent_term_category",
        ),
        sa.CheckConstraint("weight > 0 AND weight <= 1", name="ck_intent_term_weight"),
        sa.UniqueConstraint("term_type", "term", name="uq_intent_term_type_term"),
    )
    op.create_index("idx_intent_term_type_active", "intent_term", ["term_type", "is_active"])


def downgrade() -> None:
    """反向回滚：先删索引，再删表。"""
    op.drop_index("idx_intent_term_type_active", table_name="intent_term")
    op.drop_table("intent_term")
