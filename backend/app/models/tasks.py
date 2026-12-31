"""任务运行模型：task_state（游标与游标时间）与 task_run（每次执行记录）。

对应 design.md §9 与说明书 3.5：采集失败熔断依赖 `fail_streak`，断点续跑依赖 `cursor`，
"本次新增"统计依赖 `task_run.finished_at` 与 `added_count`（管道日口径）。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class TaskState(Base):
    """每个采集源的断点状态：游标、最后成功时间、覆盖区间、连续失败次数。"""

    __tablename__ = "task_state"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    cursor: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    coverage_start: Mapped[date | None] = mapped_column(Date)
    coverage_end: Mapped[date | None] = mapped_column(Date)
    fail_streak: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class TaskRun(Base):
    """每次任务执行一条记录。状态区分成功/部分成功/降级/失败，供后台监控展示。"""

    __tablename__ = "task_run"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running','success','partial','degraded','failed')",
            name="ck_task_run_status",
        ),
        CheckConstraint("env IN ('live','backfill')", name="ck_task_run_env"),
        CheckConstraint(
            "(env = 'live' AND target_date IS NULL) "
            "OR (env = 'backfill' AND target_date IS NOT NULL)",
            name="ck_task_run_target_date",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    task_name: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str | None] = mapped_column(Text)
    env: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'live'"))
    target_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'running'"))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    added_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed_pages: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default=text("'{}'::integer[]")
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class DailyUpdateLog(Base):
    """每日更新日志：每个业务日一条，后台与前台页脚读同一行。"""

    __tablename__ = "daily_update_log"
    __table_args__ = (
        UniqueConstraint("log_date", name="uq_daily_update_log_date"),
        CheckConstraint("new_clusters >= 0", name="ck_daily_update_log_new_clusters"),
        CheckConstraint("published_clusters >= 0", name="ck_daily_update_log_published_clusters"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    log_date: Mapped[date] = mapped_column(Date, nullable=False)
    data_cutoff: Mapped[date | None] = mapped_column(Date)
    source_added: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    new_clusters: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    published_clusters: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class NotificationChannel(Base):
    """告警外发渠道配置预留表（D12）：本点只建空表，不实现具体通道。"""

    __tablename__ = "notification_channel"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    channel_type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
