"""内容与采集目录相关模型：category / product / raw_review / evidence / suggest_term。

对应 design.md §3.2。`category` 与 `product` 是采集目录的唯一运行时真相（不在文件里）。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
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
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Category(Base):
    """品类（13 个）。`code` 唯一，是配置与聚合维度的稳定标识。"""

    __tablename__ = "category"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Product(Base):
    """被采产品。`itunes_track_id` 唯一；采集开关与软删除都在这里，改它不改代码。"""

    __tablename__ = "product"
    __table_args__ = (
        CheckConstraint(
            "last_collect_status IN ('never','pending','running','success','partial','failed')",
            name="ck_product_last_collect_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    itunes_track_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    bundle_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_en: Mapped[str | None] = mapped_column(Text)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    category_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("category.id"))
    seller: Mapped[str | None] = mapped_column(Text)
    avg_rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    rating_count: Mapped[int | None] = mapped_column(Integer)
    current_version: Mapped[str | None] = mapped_column(Text)
    version_date: Mapped[date | None] = mapped_column(Date)
    coverage_start: Mapped[date | None] = mapped_column(Date)
    coverage_end: Mapped[date | None] = mapped_column(Date)
    collect_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    note: Mapped[str | None] = mapped_column(Text)
    added_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id"))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_collect_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'never'")
    )
    last_collect_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class RawReview(Base):
    """原始评论落库（只追加）。同一产品同一条评论由 `(product_id, source_ref)` 唯一约束兜底。"""

    __tablename__ = "raw_review"
    __table_args__ = (
        UniqueConstraint("product_id", "source_ref", name="uq_raw_review_source"),
        CheckConstraint("env IN ('live','backfill')", name="ck_raw_review_env"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("product.id"), nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    env: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'live'"))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Evidence(Base):
    """清洗后的可引用证据。展示层只允许读 `summary_60`，`body` 不得整段外泄。"""

    __tablename__ = "evidence"
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_evidence_rating"),
        CheckConstraint("env IN ('live','backfill')", name="ck_evidence_env"),
        Index("idx_evidence_date", text("review_date DESC")),
        Index("idx_evidence_product", text("product_id, review_date DESC")),
        Index("idx_evidence_theme", text("theme_id, review_date DESC")),
        # 部分索引（只覆盖待归类行），由迁移用原生 SQL 建，列在 migrations/env.py 的 MANUAL_INDEXES
        Index(
            "idx_evidence_unclassified",
            "id",
            postgresql_where=text("theme_classified_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("product.id"), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    author_hash: Mapped[str | None] = mapped_column(Text)
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    summary_60: Mapped[str | None] = mapped_column(Text)
    lang: Mapped[str | None] = mapped_column(Text, server_default=text("'zh'"))
    review_date: Mapped[date] = mapped_column(Date, nullable=False)
    published_raw: Mapped[str | None] = mapped_column(Text)
    app_version: Mapped[str | None] = mapped_column(Text)
    theme_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("theme.id"))
    theme_classified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    theme_audit: Mapped[dict | None] = mapped_column(JSONB)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))
    env: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'live'"))
    dedup_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class SuggestTerm(Base):
    """搜索联想词原始记录。同一 (source, term, seed, fetched_date) 只留一条。"""

    __tablename__ = "suggest_term"
    __table_args__ = (
        UniqueConstraint("source", "term", "seed", "fetched_date", name="uq_suggest_term"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    term: Mapped[str] = mapped_column(Text, nullable=False)
    seed: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_date: Mapped[date] = mapped_column(Date, nullable=False)
    position: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class DemandProbe(Base):
    """搜索需求探针：清洗后的需求句 + 跨源排名聚合（原始联想在 suggest_term）。"""

    __tablename__ = "demand_probe"
    __table_args__ = (
        UniqueConstraint("normalized_term", name="uq_demand_probe_normalized"),
        CheckConstraint(
            "source_count >= 0 AND source_count <= 4",
            name="ck_demand_probe_sources",
        ),
        CheckConstraint("best_rank >= 1", name="ck_demand_probe_best_rank"),
        CheckConstraint("days_seen >= 0", name="ck_demand_probe_days"),
        Index(
            "idx_demand_probe_order",
            text("source_count DESC"),
            text("best_rank ASC"),
            text("last_seen DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    term: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_term: Mapped[str] = mapped_column(Text, nullable=False)
    raw_examples: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    sources: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    best_rank: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("999"))
    days_seen: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    first_seen: Mapped[date | None] = mapped_column(Date)
    last_seen: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
