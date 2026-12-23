"""首版全量表结构：19 张表 + 扩展 + 特殊索引。

Revision ID: 0001
Revises:
Create Date: 2026-12-23

设计依据：docs/design.md §3。downgrade 只删表，不删 `vector` / `pg_trgm` 扩展
（扩展属共享实例资源，删除会波及其它库；GWT-3 允许"扩展之外不残留对象"）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    """建扩展 → 建 19 张表 → 建索引。"""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # 1. category
    op.create_table(
        "category",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 2. app_user（product.added_by / cluster.published_by 等 FK 需要它先存在）
    op.create_table(
        "app_user",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False, server_default=sa.text("'user'")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("role IN ('user','admin')", name="ck_app_user_role"),
    )

    # 3. product
    op.create_table(
        "product",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("itunes_track_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("bundle_id", sa.Text()),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text()),
        sa.Column(
            "aliases",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("category.id")),
        sa.Column("seller", sa.Text()),
        sa.Column("avg_rating", sa.Numeric(3, 2)),
        sa.Column("rating_count", sa.Integer()),
        sa.Column("current_version", sa.Text()),
        sa.Column("version_date", sa.Date()),
        sa.Column("coverage_start", sa.Date()),
        sa.Column("coverage_end", sa.Date()),
        sa.Column("collect_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("note", sa.Text()),
        sa.Column("added_by", sa.BigInteger(), sa.ForeignKey("app_user.id")),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 4. theme
    op.create_table(
        "theme",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.BigInteger(), sa.ForeignKey("theme.id")),
        sa.Column(
            "keywords",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "regex_patterns",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 5. raw_review
    op.create_table(
        "raw_review",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("product_id", sa.BigInteger(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("product_id", "source_ref", name="uq_raw_review_source"),
    )

    # 6. evidence（含 pgvector 列；两条特殊索引在下方用原生 SQL 建）
    op.create_table(
        "evidence",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("product_id", sa.BigInteger(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("author_hash", sa.Text()),
        sa.Column("rating", sa.SmallInteger()),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("summary_60", sa.Text()),
        sa.Column("lang", sa.Text(), server_default=sa.text("'zh'")),
        sa.Column("review_date", sa.Date(), nullable=False),
        sa.Column("published_raw", sa.Text()),
        sa.Column("app_version", sa.Text()),
        sa.Column("theme_id", sa.BigInteger(), sa.ForeignKey("theme.id")),
        # pgvector 的 vector(1024)；维度与 bge-m3 输出一致（A3）
        sa.Column("embedding", Vector(1024)),
        sa.Column("env", sa.Text(), nullable=False, server_default=sa.text("'live'")),
        sa.Column("dedup_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_evidence_rating"),
        sa.CheckConstraint("env IN ('live','backfill')", name="ck_evidence_env"),
    )
    op.execute("CREATE INDEX idx_evidence_date ON evidence (review_date DESC)")
    op.execute("CREATE INDEX idx_evidence_product ON evidence (product_id, review_date DESC)")
    op.execute("CREATE INDEX idx_evidence_theme ON evidence (theme_id, review_date DESC)")
    op.execute("CREATE INDEX idx_evidence_body_trgm ON evidence USING gin (body gin_trgm_ops)")
    op.execute(
        "CREATE INDEX idx_evidence_emb ON evidence USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )

    # 7. suggest_term
    op.create_table(
        "suggest_term",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("seed", sa.Text(), nullable=False),
        sa.Column("fetched_date", sa.Date(), nullable=False),
        sa.Column("position", sa.SmallInteger()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("source", "term", "seed", "fetched_date", name="uq_suggest_term"),
    )

    # 8. cluster
    op.create_table(
        "cluster",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("one_liner", sa.Text()),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("category.id")),
        sa.Column("theme_id", sa.BigInteger(), sa.ForeignKey("theme.id")),
        sa.Column(
            "scene_tags",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "audience_tags",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("counter_evidence", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("gap_score", sa.Numeric(5, 2)),
        sa.Column("signal_level", sa.Text()),
        sa.Column("trend", sa.Text()),
        sa.Column("evidence_count", sa.Integer(), server_default=sa.text("0")),
        sa.Column("product_count", sa.Integer(), server_default=sa.text("0")),
        sa.Column("coverage_start", sa.Date()),
        sa.Column("coverage_end", sa.Date()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("published_by", sa.BigInteger(), sa.ForeignKey("app_user.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("status IN ('draft','published','archived')", name="ck_cluster_status"),
        sa.CheckConstraint("signal_level IN ('A','B','C')", name="ck_cluster_signal"),
        sa.CheckConstraint("trend IN ('up','flat','down')", name="ck_cluster_trend"),
    )
    op.execute("CREATE INDEX idx_cluster_status ON cluster (status, gap_score DESC NULLS LAST)")
    op.execute("CREATE INDEX idx_cluster_title_trgm ON cluster USING gin (title gin_trgm_ops)")

    # 9. cluster_evidence
    op.create_table(
        "cluster_evidence",
        sa.Column(
            "cluster_id",
            sa.BigInteger(),
            sa.ForeignKey("cluster.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("evidence_id", sa.BigInteger(), sa.ForeignKey("evidence.id"), primary_key=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 10. cluster_version
    op.create_table(
        "cluster_version",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("cluster_id", sa.BigInteger(), sa.ForeignKey("cluster.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("published_by", sa.BigInteger(), sa.ForeignKey("app_user.id")),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("cluster_id", "version", name="uq_cluster_version"),
    )

    # 11. snapshot
    op.create_table(
        "snapshot",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("scope_id", sa.BigInteger()),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("scope IN ('global','product','cluster')", name="ck_snapshot_scope"),
        sa.UniqueConstraint(
            "scope",
            "scope_id",
            "snapshot_date",
            name="uq_snapshot_scope_day",
            postgresql_nulls_not_distinct=True,
        ),
    )

    # 12. task_state
    op.create_table(
        "task_state",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("source", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "cursor",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("coverage_start", sa.Date()),
        sa.Column("coverage_end", sa.Date()),
        sa.Column("fail_streak", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 13. task_run
    op.create_table(
        "task_run",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("task_name", sa.Text(), nullable=False),
        sa.Column("source", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'running'")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("added_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "failed_pages",
            postgresql.ARRAY(sa.Integer()),
            nullable=False,
            server_default=sa.text("'{}'::integer[]"),
        ),
        sa.Column("error_message", sa.Text()),
        sa.Column("trace_id", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "status IN ('running','success','partial','degraded','failed')",
            name="ck_task_run_status",
        ),
    )

    # 14. user_session
    op.create_table(
        "user_session",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 15. favorite
    op.create_table(
        "favorite",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "cluster_id",
            sa.BigInteger(),
            sa.ForeignKey("cluster.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("user_id", "cluster_id", name="uq_favorite_user_cluster"),
    )

    # 16. feedback
    op.create_table(
        "feedback",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.Column("target_type", sa.Text(), nullable=False, server_default=sa.text("'general'")),
        sa.Column("target_id", sa.BigInteger()),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), unique=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("handled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "target_type IN ('cluster','product','search','general')",
            name="ck_feedback_target_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending','accepted','rejected')", name="ck_feedback_status"
        ),
    )

    # 17. search_log
    op.create_table(
        "search_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("intent", sa.Text()),
        sa.Column("result_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ip_hash", sa.Text()),
        sa.Column("anon_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )

    # 18. watch（一期仅建表）
    op.create_table(
        "watch",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.BigInteger()),
        sa.Column("keyword", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "target_type IN ('cluster','keyword','product')", name="ck_watch_target_type"
        ),
        sa.UniqueConstraint(
            "user_id",
            "target_type",
            "target_id",
            name="uq_watch_user_target",
            postgresql_nulls_not_distinct=True,
        ),
    )

    # 19. export_log（一期仅建表）
    op.create_table(
        "export_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "cluster_id",
            sa.BigInteger(),
            sa.ForeignKey("cluster.id", ondelete="SET NULL"),
        ),
        sa.Column("format", sa.Text(), nullable=False, server_default=sa.text("'markdown'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )


def downgrade() -> None:
    """按依赖逆序删表（扩展保留，见文件头说明）。"""
    for table in (
        "export_log",
        "watch",
        "search_log",
        "feedback",
        "favorite",
        "user_session",
        "task_run",
        "task_state",
        "snapshot",
        "cluster_version",
        "cluster_evidence",
        "cluster",
        "suggest_term",
        "evidence",
        "raw_review",
        "theme",
        "product",
        "app_user",
        "category",
    ):
        op.drop_table(table)
