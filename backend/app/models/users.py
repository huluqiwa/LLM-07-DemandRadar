"""用户与用户行为模型：app_user / user_session / favorite / feedback / search_log / watch /
export_log。

对应 design.md §3.1 / §8 与 A1 决策（JWT refresh token 落库支持撤销）。
`watch` 与 `export_log` 一期仅建表、不写业务，为 3.4 架构预留。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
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


class WatchKeyword(Base):
    """用户监控词（DR-049）。`watch` 表保留为二期通用订阅预留，本表只服务关键词监控。"""

    __tablename__ = "watch_keyword"
    __table_args__ = (
        UniqueConstraint("user_id", "normalized_keyword", name="uq_watch_keyword_user_normalized"),
        CheckConstraint("status IN ('active','disabled')", name="ck_watch_keyword_status"),
        CheckConstraint("hit_count >= 0", name="ck_watch_keyword_hit_count"),
        Index(
            "idx_watch_keyword_status_checked",
            text("status"),
            text("last_checked_at ASC NULLS FIRST"),
        ),
        Index(
            "idx_watch_keyword_user_created",
            text("user_id"),
            text("created_at DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    keyword: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_keyword: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"))
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_hit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class WatchHit(Base):
    """监控词命中：某源某日出现的一条公开联想词。"""

    __tablename__ = "watch_hit"
    __table_args__ = (
        UniqueConstraint("watch_id", "source", "normalized_term", name="uq_watch_hit"),
        CheckConstraint("seen_count >= 1", name="ck_watch_hit_seen_count"),
        CheckConstraint("position IS NULL OR position >= 1", name="ck_watch_hit_position"),
        Index(
            "idx_watch_hit_watch_seen",
            text("watch_id"),
            text("last_seen DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    watch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("watch_keyword.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    term: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_term: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen: Mapped[date] = mapped_column(Date, nullable=False)
    last_seen: Mapped[date] = mapped_column(Date, nullable=False)
    seen_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    position: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class OnDemandJob(Base):
    """按词异步补采任务（DR-051）；结果只给发起人，不自动公开。"""

    __tablename__ = "on_demand_job"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','success','partial','failed')",
            name="ck_on_demand_job_status",
        ),
        CheckConstraint("item_count >= 0", name="ck_on_demand_job_items"),
        Index(
            "idx_on_demand_job_user",
            text("user_id"),
            text("created_at DESC"),
        ),
        Index(
            "idx_on_demand_job_status",
            text("status"),
            text("created_at"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    keyword: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_keyword: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OnDemandItem(Base):
    """按词补采的临时评论摘要；不进 evidence/搜索/榜单。"""

    __tablename__ = "on_demand_item"
    __table_args__ = (
        UniqueConstraint("job_id", "source_ref", name="uq_on_demand_item_source"),
        CheckConstraint(
            "rating IS NULL OR rating BETWEEN 1 AND 5", name="ck_on_demand_item_rating"
        ),
        Index(
            "idx_on_demand_item_job",
            text("job_id"),
            text("review_date DESC"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("on_demand_job.id", ondelete="CASCADE"), nullable=False
    )
    track_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_name: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    review_date: Mapped[date] = mapped_column(Date, nullable=False)
    summary_60: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ExportLog(Base):
    """导出记录（DR-054 启用：导出与分享创建/撤销各记一行，不存内容）。"""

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


class ExportShare(Base):
    """只读分享链接（DR-054，迁移 0010）：只存 token 的 SHA-256，不存明文。"""

    __tablename__ = "export_share"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_export_share_token_hash"),
        CheckConstraint("expires_at > created_at", name="ck_export_share_expiry"),
        Index("idx_export_share_cluster_creator", "cluster_id", "created_by"),
        Index("idx_export_share_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    cluster_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("cluster.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
