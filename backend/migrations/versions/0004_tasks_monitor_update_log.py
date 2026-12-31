"""任务监控与更新日志：env 标记、target_date、daily_update_log 与 notification_channel。

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-31

设计依据：docs/design-briefs/DR-045.md §4.1。
downgrade 只回滚本迁移新增的列/约束/表/索引。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """新增 env 标记、目标日期、每日更新日志与通知渠道预留表。"""
    op.add_column(
        "raw_review",
        sa.Column("env", sa.Text(), nullable=False, server_default=sa.text("'live'")),
    )
    op.create_check_constraint("ck_raw_review_env", "raw_review", "env IN ('live','backfill')")

    op.add_column(
        "task_run",
        sa.Column("env", sa.Text(), nullable=False, server_default=sa.text("'live'")),
    )
    op.add_column("task_run", sa.Column("target_date", sa.Date(), nullable=True))
    op.create_check_constraint("ck_task_run_env", "task_run", "env IN ('live','backfill')")
    op.create_check_constraint(
        "ck_task_run_target_date",
        "task_run",
        "(env = 'live' AND target_date IS NULL) "
        "OR (env = 'backfill' AND target_date IS NOT NULL)",
    )
    op.execute(
        "CREATE INDEX idx_task_run_monitor ON task_run "
        "(source, task_name, started_at DESC, id DESC)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_task_run_backfill_running ON task_run (source, target_date) "
        "WHERE env = 'backfill' AND status = 'running'"
    )

    op.create_table(
        "daily_update_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("log_date", sa.Date(), nullable=False),
        sa.Column("data_cutoff", sa.Date()),
        sa.Column(
            "source_added",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("new_clusters", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("published_clusters", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("log_date", name="uq_daily_update_log_date"),
        sa.CheckConstraint("new_clusters >= 0", name="ck_daily_update_log_new_clusters"),
        sa.CheckConstraint(
            "published_clusters >= 0", name="ck_daily_update_log_published_clusters"
        ),
    )
    op.create_index("idx_daily_update_log_date", "daily_update_log", ["log_date"])

    op.create_table(
        "notification_channel",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("channel_type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "config",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )


def downgrade() -> None:
    """反向回滚：先删新表/索引，再删列与约束。"""
    op.drop_table("notification_channel")
    op.drop_index("idx_daily_update_log_date", table_name="daily_update_log")
    op.drop_table("daily_update_log")
    op.execute("DROP INDEX IF EXISTS uq_task_run_backfill_running")
    op.execute("DROP INDEX IF EXISTS idx_task_run_monitor")
    op.drop_constraint("ck_task_run_target_date", "task_run", type_="check")
    op.drop_constraint("ck_task_run_env", "task_run", type_="check")
    op.drop_column("task_run", "target_date")
    op.drop_column("task_run", "env")
    op.drop_constraint("ck_raw_review_env", "raw_review", type_="check")
    op.drop_column("raw_review", "env")
