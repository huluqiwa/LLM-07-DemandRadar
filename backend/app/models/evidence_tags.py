"""DR-053 结构化需求标签模型：`evidence_tag` 与 `evidence_tag_processed`。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EvidenceTag(Base):
    """证据的结构化标签（人工审核后进入公开机会简报）。"""

    __tablename__ = "evidence_tag"
    __table_args__ = (
        UniqueConstraint("evidence_id", "tag_type", "value", name="uq_evidence_tag_value"),
        CheckConstraint(
            "tag_type IN ('jtbd','trigger','workaround','switching_intent',"
            "'requested_feature','willingness_to_pay','segment')",
            name="ck_evidence_tag_type",
        ),
        CheckConstraint("char_length(value) BETWEEN 1 AND 120", name="ck_evidence_tag_value_len"),
        CheckConstraint("char_length(quote_60) BETWEEN 1 AND 60", name="ck_evidence_tag_quote_len"),
        CheckConstraint("confidence IN ('high','medium','low')", name="ck_evidence_tag_confidence"),
        CheckConstraint("method IN ('rule','llm','manual')", name="ck_evidence_tag_method"),
        CheckConstraint(
            "status IN ('pending','approved','rejected')", name="ck_evidence_tag_status"
        ),
        Index("idx_evidence_tag_status_type", "status", "tag_type"),
        Index("idx_evidence_tag_evidence", "evidence_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("evidence.id", ondelete="CASCADE"), nullable=False
    )
    tag_type: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    quote_60: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        onupdate=func.now(),
    )


class EvidenceTagProcessed(Base):
    """已抽取证据标记：避免重复调用模型，并让 bulk 数据可分批推进。"""

    __tablename__ = "evidence_tag_processed"
    __table_args__ = (
        CheckConstraint(
            "status IN ('success','rules_only')",
            name="ck_evidence_tag_processed_status",
        ),
        CheckConstraint("tag_count >= 0", name="ck_evidence_tag_processed_count"),
    )

    evidence_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    tag_count: Mapped[int] = mapped_column("tag_count", nullable=False, server_default=text("0"))
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
