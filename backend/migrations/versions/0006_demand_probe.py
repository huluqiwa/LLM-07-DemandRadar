"""需求探针：demand_probe 聚合表（DR-048）。

Revision ID: 0006
Revises: 0005
Create Date: 2027-01-01

设计依据：docs/design-briefs/DR-048.md §4.1。
原始联想仍写 suggest_term；本表只存清洗后的需求句与跨源聚合。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """新增需求探针聚合表与排序索引。"""
    op.create_table(
        "demand_probe",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("normalized_term", sa.Text(), nullable=False),
        sa.Column(
            "raw_examples",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "sources",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("source_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("best_rank", sa.Integer(), nullable=False, server_default=sa.text("999")),
        sa.Column("days_seen", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("first_seen", sa.Date()),
        sa.Column("last_seen", sa.Date()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("normalized_term", name="uq_demand_probe_normalized"),
        sa.CheckConstraint(
            "source_count >= 0 AND source_count <= 4", name="ck_demand_probe_sources"
        ),
        sa.CheckConstraint("best_rank >= 1", name="ck_demand_probe_best_rank"),
        sa.CheckConstraint("days_seen >= 0", name="ck_demand_probe_days"),
    )
    op.create_index(
        "idx_demand_probe_order",
        "demand_probe",
        ["source_count", "best_rank", "last_seen"],
        postgresql_ops={"source_count": "DESC", "best_rank": "ASC", "last_seen": "DESC"},
    )


def downgrade() -> None:
    """反向回滚：删索引与表。"""
    op.drop_index("idx_demand_probe_order", table_name="demand_probe")
    op.drop_table("demand_probe")
