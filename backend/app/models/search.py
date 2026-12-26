"""搜索意图词表模型：`intent_term` 表（DR-034）。

`term_type='evaluative'` 为评价性词（不挂品类），`term_type='category'` 为品类别名
（必须挂 category_id）。运行期只读本表；初始数据由 CLI 从种子文件幂等写入。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class IntentTerm(Base):
    """意图词表的一行：评价性词或品类别名。"""

    __tablename__ = "intent_term"
    __table_args__ = (
        CheckConstraint(
            "term_type IN ('evaluative','category')",
            name="ck_intent_term_type",
        ),
        CheckConstraint(
            "(term_type = 'category' AND category_id IS NOT NULL) "
            "OR (term_type = 'evaluative' AND category_id IS NULL)",
            name="ck_intent_term_category",
        ),
        CheckConstraint("weight > 0 AND weight <= 1", name="ck_intent_term_weight"),
        UniqueConstraint("term_type", "term", name="uq_intent_term_type_term"),
        Index("idx_intent_term_type_active", "term_type", "is_active"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    term: Mapped[str] = mapped_column(Text, nullable=False)
    term_type: Mapped[str] = mapped_column(Text, nullable=False)
    category_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("category.id"))
    weight: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, server_default=text("1.00")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
