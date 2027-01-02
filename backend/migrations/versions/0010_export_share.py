"""只读分享链接：export_share（DR-054）。

Revision ID: 0010
Revises: 0009
Create Date: 2027-01-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """创建只读分享链接表。"""
    op.create_table(
        "export_share",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column(
            "cluster_id",
            sa.BigInteger(),
            sa.ForeignKey("cluster.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("token_hash", name="uq_export_share_token_hash"),
        sa.CheckConstraint("expires_at > created_at", name="ck_export_share_expiry"),
    )
    op.create_index(
        "idx_export_share_cluster_creator", "export_share", ["cluster_id", "created_by"]
    )
    op.create_index("idx_export_share_expires", "export_share", ["expires_at"])


def downgrade() -> None:
    """反向回滚：删除分享表。"""
    op.drop_index("idx_export_share_expires", table_name="export_share")
    op.drop_index("idx_export_share_cluster_creator", table_name="export_share")
    op.drop_table("export_share")
