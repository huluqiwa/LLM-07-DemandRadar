"""主题与需求簇模型：theme / cluster / cluster_evidence / cluster_version。

对应 design.md §3.2。簇状态机只有 draft → published → archived（8.5.6），
`cluster_version` 保存每次发布的整行 JSON 快照，前台只读已发布快照。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Theme(Base):
    """抱怨主题（树形）。关键词/正则/优先级存库，代码中不允许出现主题关键词字面量。"""

    __tablename__ = "theme"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("theme.id"))
    keywords: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    regex_patterns: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ThemeCandidate(Base):
    """主题归类的未命中候选池：一条证据最多一条候选，供运营补词（DR-021 / DR-044）。

    `snippet` 入库时取 evidence.summary_60（≤60 字）；`status` 流转：
    pending → resolved（重算命中）/ ignored（运营显式忽略）。
    """

    __tablename__ = "theme_candidate"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','resolved','ignored')", name="ck_theme_candidate_status"
        ),
        UniqueConstraint("evidence_id", name="uq_theme_candidate_evidence"),
        Index("idx_theme_candidate_status", "status", "created_at"),
        Index("idx_theme_candidate_product", "product_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("evidence.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("product.id"), nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    resolved_theme_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("theme.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Cluster(Base):
    """需求簇（前台展示对象）。`status='draft'` 的簇不得出现在前台任何查询结果中。"""

    __tablename__ = "cluster"
    __table_args__ = (
        CheckConstraint("status IN ('draft','published','archived')", name="ck_cluster_status"),
        CheckConstraint("signal_level IN ('A','B','C')", name="ck_cluster_signal"),
        CheckConstraint("trend IN ('up','flat','down')", name="ck_cluster_trend"),
        Index("idx_cluster_status", text("status, gap_score DESC NULLS LAST")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    one_liner: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("category.id"))
    theme_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("theme.id"))
    scene_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    audience_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    counter_evidence: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    gap_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    signal_level: Mapped[str | None] = mapped_column(Text)
    trend: Mapped[str | None] = mapped_column(Text)
    evidence_count: Mapped[int | None] = mapped_column(Integer, server_default=text("0"))
    product_count: Mapped[int | None] = mapped_column(Integer, server_default=text("0"))
    coverage_start: Mapped[date | None] = mapped_column(Date)
    coverage_end: Mapped[date | None] = mapped_column(Date)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ClusterEvidence(Base):
    """簇与证据多对多。复合主键天然去重。"""

    __tablename__ = "cluster_evidence"

    cluster_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cluster.id", ondelete="CASCADE"), primary_key=True
    )
    evidence_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("evidence.id"), primary_key=True
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ClusterVersion(Base):
    """已发布簇的历史快照 `(cluster_id, version)` 唯一。"""

    __tablename__ = "cluster_version"
    __table_args__ = (UniqueConstraint("cluster_id", "version", name="uq_cluster_version"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    cluster_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cluster.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id"))
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
