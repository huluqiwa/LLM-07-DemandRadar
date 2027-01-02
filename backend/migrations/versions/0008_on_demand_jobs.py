"""异步按词补采：on_demand_job + on_demand_item（DR-051）。

Revision ID: 0008
Revises: 0007
Create Date: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """创建任务与临时证据表。"""
    op.create_table(
        "on_demand_job",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("normalized_keyword", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued','running','success','partial','failed')",
            name="ck_on_demand_job_status",
        ),
        sa.CheckConstraint("item_count >= 0", name="ck_on_demand_job_items"),
    )
    op.create_index(
        "idx_on_demand_job_user",
        "on_demand_job",
        ["user_id", "created_at"],
        postgresql_ops={"created_at": "DESC"},
    )
    op.create_index("idx_on_demand_job_status", "on_demand_job", ["status", "created_at"])
    op.create_table(
        "on_demand_item",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "job_id",
            sa.BigInteger(),
            sa.ForeignKey("on_demand_job.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("track_id", sa.BigInteger(), nullable=False),
        sa.Column("product_name", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("rating", sa.SmallInteger()),
        sa.Column("review_date", sa.Date(), nullable=False),
        sa.Column("summary_60", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("job_id", "source_ref", name="uq_on_demand_item_source"),
        sa.CheckConstraint(
            "rating IS NULL OR rating BETWEEN 1 AND 5", name="ck_on_demand_item_rating"
        ),
    )
    op.create_index(
        "idx_on_demand_item_job",
        "on_demand_item",
        ["job_id", "review_date"],
        postgresql_ops={"review_date": "DESC"},
    )


def downgrade() -> None:
    """反向回滚：先删临时证据，再删任务。"""
    op.drop_index("idx_on_demand_item_job", table_name="on_demand_item")
    op.drop_table("on_demand_item")
    op.drop_index("idx_on_demand_job_status", table_name="on_demand_job")
    op.drop_index("idx_on_demand_job_user", table_name="on_demand_job")
    op.drop_table("on_demand_job")
