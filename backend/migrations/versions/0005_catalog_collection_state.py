"""采集目录：product 最近采集状态三列（DR-047）。

Revision ID: 0005
Revises: 0004
Create Date: 2027-01-01

设计依据：docs/design-briefs/DR-047.md §4.1。
downgrade 只回滚本迁移新增的列/约束。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增单产品采集状态列，并用 live 原始评论回填已有目录。"""
    op.add_column("product", sa.Column("last_collected_at", sa.DateTime(timezone=True)))
    op.add_column(
        "product",
        sa.Column(
            "last_collect_status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'never'"),
        ),
    )
    op.add_column("product", sa.Column("last_collect_error", sa.Text()))
    op.create_check_constraint(
        "ck_product_last_collect_status",
        "product",
        "last_collect_status IN ('never','pending','running','success','partial','failed')",
    )
    op.execute(
        """
        UPDATE product AS p
        SET last_collected_at = x.max_fetched_at,
            last_collect_status = 'success',
            last_collect_error = NULL
        FROM (
            SELECT product_id, max(fetched_at) AS max_fetched_at
            FROM raw_review
            WHERE env = 'live'
            GROUP BY product_id
        ) AS x
        WHERE p.id = x.product_id
        """
    )


def downgrade() -> None:
    """反向回滚：先删约束，再删三列。"""
    op.drop_constraint("ck_product_last_collect_status", "product", type_="check")
    op.drop_column("product", "last_collect_error")
    op.drop_column("product", "last_collect_status")
    op.drop_column("product", "last_collected_at")
