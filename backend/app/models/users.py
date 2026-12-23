"""用户与用户行为模型：app_user / user_session / favorite / feedback / search_log / watch /
export_log。

对应 design.md §3.1 / §8 与 A1 决策（JWT refresh token 落库支持撤销）。
`watch` 与 `export_log` 一期仅建表、不写业务，为 3.4 架构预留。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AppUser(Base):
    """用户（普通 / 运营两种角色）。密码只存 bcrypt 哈希，登录失败计数用于锁定。"""

    __tablename__ = "app_user"
    __table_args__ = (CheckConstraint("role IN ('user','admin')", name="ck_app_user_role"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'user'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    failed_login_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class UserSession(Base):
    """刷新令牌落库。只存 `token_hash`，支持撤销（`revoked_at`）与踢下线。"""

    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Favorite(Base):
    """收藏需求卡。`(user_id, cluster_id)` 唯一约束同时充当写操作的幂等约束。"""

    __tablename__ = "favorite"
    __table_args__ = (UniqueConstraint("user_id", "cluster_id", name="uq_favorite_user_cluster"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    cluster_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cluster.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Feedback(Base):
    """用户反馈 / 搜索纠错，写入候选池等运营处理。`idempotency_key` 唯一保证重复提交不产生新行。"""

    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('cluster','product','search','general')",
            name="ck_feedback_target_type",
        ),
        CheckConstraint("status IN ('pending','accepted','rejected')", name="ck_feedback_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
    target_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'general'"))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SearchLog(Base):
    """搜索日志。保留 90 天后匿名化（`anon_at` 标记匿名化时刻，见 A5）。"""

    __tablename__ = "search_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
    query: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(Text)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    ip_hash: Mapped[str | None] = mapped_column(Text)
    anon_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Watch(Base):
    """监控订阅（一期仅建表，不写业务；3.4 架构预留）。"""

    __tablename__ = "watch"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('cluster','keyword','product')", name="ck_watch_target_type"
        ),
        UniqueConstraint(
            "user_id",
            "target_type",
            "target_id",
            name="uq_watch_user_target",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    keyword: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ExportLog(Base):
    """导出记录（一期仅建表，不写业务；3.4 架构预留）。"""

    __tablename__ = "export_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    cluster_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("cluster.id", ondelete="SET NULL")
    )
    format: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'markdown'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
