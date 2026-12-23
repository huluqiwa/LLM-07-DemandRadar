"""指标与快照模型：snapshot。

对应 design.md §3.1 / §4：每日快照按 `(scope, scope_id, snapshot_date)` 唯一，
`scope='global'` 时 `scope_id` 为 NULL，依赖 PG15+ 的 `NULLS NOT DISTINCT` 才能去重。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Snapshot(Base):
    """每日指标快照。指标全部由 SQL 计算后写入 JSONB，模型不参与计算。"""

    __tablename__ = "snapshot"
    __table_args__ = (
        CheckConstraint("scope IN ('global','product','cluster')", name="ck_snapshot_scope"),
        UniqueConstraint(
            "scope",
            "scope_id",
            "snapshot_date",
            name="uq_snapshot_scope_day",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    scope_id: Mapped[int | None] = mapped_column(BigInteger)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
