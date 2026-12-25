"""主题归类：evidence 的归类标记/落选审计列 + theme_candidate 候选池表。

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-26

设计依据：docs/design-briefs/DR-021.md §3。
- `evidence.theme_classified_at`：归类时间戳；NULL = 待归类
  （部分索引 `idx_evidence_unclassified` 只覆盖它）
- `evidence.theme_audit`：JSONB，落选主题审计 {winner, matched}
- `theme_candidate`：未命中候选池，evidence_id 唯一
downgrade 反向删索引 / 表 / 列，不影响 0001 的任何对象。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """加列 + 部分索引 + 候选池表。"""
    op.add_column("evidence", sa.Column("theme_classified_at", sa.DateTime(timezone=True)))
    op.add_column("evidence", sa.Column("theme_audit", postgresql.JSONB()))
    # 部分索引由原生 SQL 建（与 0001 的表达式索引同一约定），
    # 列在 migrations/env.py 的 MANUAL_INDEXES
    op.execute(
        "CREATE INDEX idx_evidence_unclassified ON evidence (id) "
        "WHERE theme_classified_at IS NULL"
    )

    op.create_table(
        "theme_candidate",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "evidence_id",
            sa.BigInteger(),
            sa.ForeignKey("evidence.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("product_id", sa.BigInteger(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("resolved_theme_id", sa.BigInteger(), sa.ForeignKey("theme.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("evidence_id", name="uq_theme_candidate_evidence"),
        sa.CheckConstraint(
            "status IN ('pending','resolved','ignored')", name="ck_theme_candidate_status"
        ),
    )
    op.create_index("idx_theme_candidate_status", "theme_candidate", ["status", "created_at"])
    op.create_index("idx_theme_candidate_product", "theme_candidate", ["product_id"])


def downgrade() -> None:
    """反向回滚：先删索引与表，再删列。"""
    op.drop_index("idx_theme_candidate_product", table_name="theme_candidate")
    op.drop_index("idx_theme_candidate_status", table_name="theme_candidate")
    op.drop_table("theme_candidate")
    op.execute("DROP INDEX IF EXISTS idx_evidence_unclassified")
    op.drop_column("evidence", "theme_audit")
    op.drop_column("evidence", "theme_classified_at")
