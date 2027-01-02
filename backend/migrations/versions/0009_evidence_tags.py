"""结构化需求标签：evidence_tag / evidence_tag_processed（DR-053）。

Revision ID: 0009
Revises: 0008
Create Date: 2027-01-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """创建证据结构化标签表。"""
    op.create_table(
        "evidence_tag",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "evidence_id",
            sa.BigInteger(),
            sa.ForeignKey("evidence.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tag_type", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("quote_60", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column(
            "reviewed_by",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("evidence_id", "tag_type", "value", name="uq_evidence_tag_value"),
        sa.CheckConstraint(
            "tag_type IN ('jtbd','trigger','workaround','switching_intent',"
            "'requested_feature','willingness_to_pay','segment')",
            name="ck_evidence_tag_type",
        ),
        sa.CheckConstraint(
            "char_length(value) BETWEEN 1 AND 120", name="ck_evidence_tag_value_len"
        ),
        sa.CheckConstraint(
            "char_length(quote_60) BETWEEN 1 AND 60", name="ck_evidence_tag_quote_len"
        ),
        sa.CheckConstraint(
            "confidence IN ('high','medium','low')", name="ck_evidence_tag_confidence"
        ),
        sa.CheckConstraint("method IN ('rule','llm','manual')", name="ck_evidence_tag_method"),
        sa.CheckConstraint(
            "status IN ('pending','approved','rejected')", name="ck_evidence_tag_status"
        ),
    )
    op.create_index("idx_evidence_tag_status_type", "evidence_tag", ["status", "tag_type"])
    op.create_index("idx_evidence_tag_evidence", "evidence_tag", ["evidence_id"])
    op.create_table(
        "evidence_tag_processed",
        sa.Column(
            "evidence_id",
            sa.BigInteger(),
            sa.ForeignKey("evidence.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("tag_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "status IN ('success','rules_only')",
            name="ck_evidence_tag_processed_status",
        ),
        sa.CheckConstraint("tag_count >= 0", name="ck_evidence_tag_processed_count"),
    )


def downgrade() -> None:
    """反向回滚：删除标签表。"""
    op.drop_table("evidence_tag_processed")
    op.drop_index("idx_evidence_tag_evidence", table_name="evidence_tag")
    op.drop_index("idx_evidence_tag_status_type", table_name="evidence_tag")
    op.drop_table("evidence_tag")
