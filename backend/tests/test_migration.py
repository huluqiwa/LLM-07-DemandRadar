"""数据表与迁移的集成测试（对应 DR-011 GWT-1 ~ GWT-4）。

需要真实 PostgreSQL（含 pgvector 扩展），CI 里由 service 容器提供；
本地直接连 compose 的 postgres（宿主端口 15432）。
测试用独立的 `demand_radar_test` 库（共用 `conftest.migrated_db`，每次会话 DROP 再 CREATE）。
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import asyncpg
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.db import TEST_DB_NAME, alembic_config, dsn_with_db, resolve_test_dsn

from app.repositories.evidence import insert_evidence

EXPECTED_TABLES = {
    "alembic_version",
    "app_user",
    "category",
    "cluster",
    "cluster_evidence",
    "cluster_version",
    "daily_update_log",
    "demand_probe",
    "evidence",
    "evidence_tag",
    "evidence_tag_processed",
    "export_log",
    "export_share",
    "favorite",
    "feedback",
    "intent_term",
    "notification_channel",
    "on_demand_item",
    "on_demand_job",
    "product",
    "raw_review",
    "search_log",
    "snapshot",
    "suggest_term",
    "task_run",
    "task_state",
    "theme",
    "theme_candidate",
    "user_session",
    "watch",
    "watch_hit",
    "watch_keyword",
}


async def _fetch(sql: str, *args: Any) -> list[asyncpg.Record]:
    """对测试库执行一条查询并返回全部行。"""
    conn = await asyncpg.connect(dsn=dsn_with_db(resolve_test_dsn(), TEST_DB_NAME))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def _tables() -> set[str]:
    rows = asyncio.run(_fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {row["tablename"] for row in rows}


def test_upgrade_head_on_empty_db(migrated_db: str) -> None:
    """GWT-1：空库 upgrade head 一次成功，31 张业务表 + alembic_version 齐备。"""
    assert _tables() == EXPECTED_TABLES


def test_dr045_task_monitor_objects(migrated_db: str) -> None:
    """迁移 0004：env/target_date 列、监控索引、部分唯一索引与两张新表齐备。"""
    raw_cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns " "WHERE table_name = 'raw_review'"
        )
    )
    assert "env" in {row["column_name"] for row in raw_cols}
    run_cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns " "WHERE table_name = 'task_run'"
        )
    )
    assert {"env", "target_date"} <= {row["column_name"] for row in run_cols}
    index_rows = asyncio.run(
        _fetch("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'task_run'")
    )
    defs = {row["indexname"]: row["indexdef"] for row in index_rows}
    assert "idx_task_run_monitor" in defs
    assert "uq_task_run_backfill_running" in defs
    assert "WHERE" in defs["uq_task_run_backfill_running"]
    log_indexes = asyncio.run(
        _fetch("SELECT indexname FROM pg_indexes WHERE tablename = 'daily_update_log'")
    )
    assert "idx_daily_update_log_date" in {row["indexname"] for row in log_indexes}


def test_dr047_catalog_state_columns(migrated_db: str) -> None:
    """迁移 0005：product 三列、默认 never 与状态 CHECK 存在。"""
    cols = asyncio.run(
        _fetch(
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'product'"
        )
    )
    by_name = {row["column_name"]: row["column_default"] for row in cols}
    assert {"last_collected_at", "last_collect_status", "last_collect_error"} <= set(by_name)
    assert "never" in str(by_name["last_collect_status"])
    checks = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'product'::regclass")
    )
    assert "ck_product_last_collect_status" in {row["conname"] for row in checks}


async def _dr045_constraint_checks() -> None:
    """DR-045 约束行为：默认 env、check 约束、部分唯一索引、日志唯一与通知空表可插入。"""
    conn = await asyncpg.connect(dsn=dsn_with_db(resolve_test_dsn(), TEST_DB_NAME))
    product_id: int | None = None
    try:
        product_id = await conn.fetchval(
            "INSERT INTO product (itunes_track_id, name) VALUES (999888, '约束测试产品') "
            "RETURNING id"
        )
        raw_id = await conn.fetchval(
            "INSERT INTO raw_review (product_id, source_ref, payload) "
            "VALUES ($1, 'constraint-raw', '{}'::jsonb) RETURNING id",
            product_id,
        )
        assert await conn.fetchval("SELECT env FROM raw_review WHERE id = $1", raw_id) == "live"
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO raw_review (product_id, source_ref, payload, env) "
                "VALUES ($1, 'bad-env', '{}'::jsonb, 'other')",
                product_id,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO task_run (task_name, source, env, target_date) "
                "VALUES ('bad-live', 'appstore_review', 'live', DATE '2026-12-20')"
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO task_run (task_name, source, env) "
                "VALUES ('bad-backfill', 'appstore_review', 'backfill')"
            )
        run_id = await conn.fetchval(
            "INSERT INTO task_run (task_name, source, env, target_date, status) "
            "VALUES ('backfill_appstore_reviews', 'appstore_review', 'backfill', "
            "DATE '2026-12-20', 'running') RETURNING id"
        )
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO task_run (task_name, source, env, target_date, status) "
                "VALUES ('backfill_appstore_reviews', 'appstore_review', 'backfill', "
                "DATE '2026-12-20', 'running')"
            )
        await conn.execute("UPDATE task_run SET status = 'success' WHERE id = $1", run_id)

        log_id = await conn.fetchval(
            "INSERT INTO daily_update_log (log_date) VALUES (DATE '2026-12-20') RETURNING id"
        )
        row = await conn.fetchrow(
            "SELECT source_added, new_clusters, published_clusters "
            "FROM daily_update_log WHERE id = $1",
            log_id,
        )
        assert row["new_clusters"] == 0 and row["published_clusters"] == 0
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute("INSERT INTO daily_update_log (log_date) VALUES (DATE '2026-12-20')")
        await conn.fetchval(
            "INSERT INTO notification_channel (channel_type, name) "
            "VALUES ('webhook', '预留渠道') RETURNING id"
        )
    finally:
        await conn.execute("DELETE FROM notification_channel")
        await conn.execute("DELETE FROM daily_update_log")
        await conn.execute(
            "DELETE FROM task_run WHERE task_name LIKE 'backfill_appstore%' "
            "OR task_name LIKE 'bad-%'"
        )
        if product_id is not None:
            await conn.execute("DELETE FROM raw_review WHERE product_id = $1", product_id)
            await conn.execute("DELETE FROM product WHERE id = $1", product_id)
        await conn.close()


def test_dr045_constraint_checks(migrated_db: str) -> None:
    """DR-045 迁移约束负向/默认值断言。"""
    asyncio.run(_dr045_constraint_checks())


def test_extensions_installed(migrated_db: str) -> None:
    """GWT-4 前置：vector 与 pg_trgm 两个扩展都已安装。"""
    rows = asyncio.run(_fetch("SELECT extname FROM pg_extension"))
    names = {row["extname"] for row in rows}
    assert {"vector", "pg_trgm"} <= names


def test_evidence_special_indexes(migrated_db: str) -> None:
    """GWT-4：evidence 上有 hnsw（vector_cosine_ops）与 gin（gin_trgm_ops）索引。"""
    rows = asyncio.run(
        _fetch("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'evidence'")
    )
    defs = {row["indexname"]: row["indexdef"] for row in rows}
    assert "idx_evidence_emb" in defs
    assert "USING hnsw" in defs["idx_evidence_emb"]
    assert "vector_cosine_ops" in defs["idx_evidence_emb"]
    assert "idx_evidence_body_trgm" in defs
    assert "USING gin" in defs["idx_evidence_body_trgm"]
    assert "gin_trgm_ops" in defs["idx_evidence_body_trgm"]
    assert "idx_evidence_unclassified" in defs
    assert "WHERE" in defs["idx_evidence_unclassified"]


def test_alembic_check_no_drift(migrated_db: str) -> None:
    """GWT-1：模型与库一致，`alembic check` 不报漂移。"""
    command.check(alembic_config())


async def _insert_product_and_evidence_twice(dsn: str) -> tuple[Any, bool, int | None, bool, int]:
    """业务场景：同一评论被两个页面返回，两次写 evidence，第二次应返回"已存在"。"""
    engine = create_async_engine(dsn)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            row = (
                await session.execute(
                    text(
                        "INSERT INTO product (itunes_track_id, name) "
                        "VALUES (:tid, :name) RETURNING id"
                    ),
                    {"tid": 999001, "name": "测试产品"},
                )
            ).first()
            product_id = int(row[0])  # type: ignore[index]
            payload = {
                "product_id": product_id,
                "source": "appstore_review",
                "channel": "appstore",
                "source_ref": "r-1",
                "source_url": "https://example.com/r-1",
                "body": "开屏广告太烦了",
                "review_date": date(2026, 12, 10),
                "dedup_hash": "hash-dup-1",
            }
            first_id, first_created = await insert_evidence(session, **payload)
            second_id, second_created = await insert_evidence(session, **payload)
            await session.commit()
            count = int((await session.execute(text("SELECT count(*) FROM evidence"))).scalar_one())
            return first_id, first_created, second_id, second_created, count
    finally:
        await engine.dispose()


def test_dedup_hash_unique_and_service_returns_exists(migrated_db: str) -> None:
    """GWT-2：同一 dedup_hash 第二次写入不抛 500，返回 created=False，表内仅 1 行。"""
    first_id, first_created, second_id, second_created, count = asyncio.run(
        _insert_product_and_evidence_twice(migrated_db)
    )
    assert first_created is True and first_id is not None
    assert second_created is False and second_id is None
    assert count == 1


async def _insert_global_snapshot_twice_and_third(dsn: str) -> None:
    """snapshot 的 (scope, scope_id=NULL, snapshot_date) 也应被唯一约束拒绝。"""
    engine = create_async_engine(dsn)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        insert_sql = text(
            "INSERT INTO snapshot (scope, scope_id, snapshot_date, metrics) "
            "VALUES ('global', NULL, :d, CAST(:m AS jsonb))"
        )
        async with factory() as session:
            await session.execute(insert_sql, {"d": date(2026, 12, 10), "m": "{}"})
            await session.commit()
        async with factory() as session:
            with pytest.raises(IntegrityError):
                await session.execute(insert_sql, {"d": date(2026, 12, 10), "m": "{}"})
                await session.commit()
            await session.rollback()
    finally:
        await engine.dispose()


def test_nullable_unique_nulls_not_distinct(migrated_db: str) -> None:
    """GWT-4 附带：scope_id 为 NULL 的全局快照同日重复写入被唯一约束拒绝。"""
    asyncio.run(_insert_global_snapshot_twice_and_third(migrated_db))


def test_downgrade_base_clears_tables(migrated_db: str) -> None:
    """GWT-3：downgrade base 后 public 下无业务表（只剩 alembic_version），扩展还在。"""
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    assert _tables() == {"alembic_version"}
    rows = asyncio.run(_fetch("SELECT extname FROM pg_extension"))
    assert {"vector", "pg_trgm"} <= {row["extname"] for row in rows}
    # 可重复升级（清理上一用例遗留的测试数据）
    command.upgrade(cfg, "head")
    assert _tables() == EXPECTED_TABLES


async def _insert_live_product_raw() -> None:
    """Insert one product + live raw for the 0005 backfill verification."""
    conn = await asyncpg.connect(dsn=dsn_with_db(resolve_test_dsn(), TEST_DB_NAME))
    try:
        product_id = await conn.fetchval(
            "INSERT INTO product (itunes_track_id, name) VALUES (990001, '迁移回填产品') "
            "RETURNING id"
        )
        await conn.execute(
            "INSERT INTO raw_review (product_id, source_ref, payload, env) "
            "VALUES ($1, 'migration-raw', '{}'::jsonb, 'live')",
            product_id,
        )
    finally:
        await conn.close()
    return None


async def _cleanup_product(track_id: int) -> None:
    """Remove the migration fixture rows."""
    conn = await asyncpg.connect(dsn=dsn_with_db(resolve_test_dsn(), TEST_DB_NAME))
    try:
        product_id = await conn.fetchval(
            "SELECT id FROM product WHERE itunes_track_id = $1", track_id
        )
        if product_id is not None:
            await conn.execute("DELETE FROM raw_review WHERE product_id = $1", product_id)
            await conn.execute("DELETE FROM product WHERE id = $1", product_id)
    finally:
        await conn.close()


def test_dr047_backfill_and_downgrade(migrated_db: str) -> None:
    """0005 backfills existing live raw; downgrade removes the three columns cleanly."""
    cfg = alembic_config()
    command.downgrade(cfg, "0004")
    cols = asyncio.run(
        _fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'product'")
    )
    names = {row["column_name"] for row in cols}
    assert {"last_collected_at", "last_collect_status", "last_collect_error"}.isdisjoint(names)
    checks = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'product'::regclass")
    )
    assert "ck_product_last_collect_status" not in {row["conname"] for row in checks}
    asyncio.run(_insert_live_product_raw())
    command.upgrade(cfg, "head")
    rows = asyncio.run(
        _fetch(
            "SELECT last_collect_status, last_collected_at FROM product "
            "WHERE itunes_track_id = 990001"
        )
    )
    assert rows[0]["last_collect_status"] == "success"
    assert rows[0]["last_collected_at"] is not None
    asyncio.run(_cleanup_product(990001))


def test_dr048_demand_probe_objects(migrated_db: str) -> None:
    """迁移 0006：demand_probe 列、唯一键/CHECK 与排序索引齐备。"""
    cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'demand_probe'"
        )
    )
    names = {row["column_name"] for row in cols}
    assert {
        "term",
        "normalized_term",
        "raw_examples",
        "sources",
        "source_count",
        "best_rank",
        "days_seen",
        "first_seen",
        "last_seen",
    } <= names
    constraints = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'demand_probe'::regclass")
    )
    con_names = {row["conname"] for row in constraints}
    assert "uq_demand_probe_normalized" in con_names
    assert "ck_demand_probe_sources" in con_names
    indexes = asyncio.run(
        _fetch("SELECT indexname FROM pg_indexes WHERE tablename = 'demand_probe'")
    )
    assert "idx_demand_probe_order" in {row["indexname"] for row in indexes}


def test_dr049_watch_objects(migrated_db: str) -> None:
    """迁移 0007：watch_keyword/watch_hit 列、唯一键/CHECK 与索引齐备。"""
    cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'watch_keyword'"
        )
    )
    names = {row["column_name"] for row in cols}
    assert {
        "keyword",
        "normalized_keyword",
        "status",
        "hit_count",
        "last_checked_at",
        "last_hit_at",
        "last_error",
    } <= names
    constraints = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'watch_keyword'::regclass")
    )
    con_names = {row["conname"] for row in constraints}
    assert "uq_watch_keyword_user_normalized" in con_names
    assert "ck_watch_keyword_status" in con_names
    hit_cols = asyncio.run(
        _fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'watch_hit'")
    )
    assert {"watch_id", "source", "term", "first_seen", "last_seen", "seen_count", "position"} <= {
        row["column_name"] for row in hit_cols
    }
    hit_constraints = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'watch_hit'::regclass")
    )
    hit_names = {row["conname"] for row in hit_constraints}
    assert {"uq_watch_hit", "ck_watch_hit_seen_count", "ck_watch_hit_position"} <= hit_names
    indexes = asyncio.run(
        _fetch("SELECT indexname FROM pg_indexes WHERE tablename IN ('watch_keyword','watch_hit')")
    )
    index_names = {row["indexname"] for row in indexes}
    assert {
        "idx_watch_keyword_status_checked",
        "idx_watch_keyword_user_created",
        "idx_watch_hit_watch_seen",
    } <= index_names
    fk_rules = asyncio.run(
        _fetch(
            "SELECT conname, confdeltype FROM pg_constraint "
            "WHERE conrelid IN ('watch_keyword'::regclass, 'watch_hit'::regclass) AND contype = 'f'"
        )
    )
    assert len(fk_rules) == 2
    assert {row["confdeltype"] for row in fk_rules} == {b"c"}


def test_dr051_on_demand_objects(migrated_db: str) -> None:
    """迁移 0008：任务/临时证据列、CHECK、索引与 CASCADE 齐备。"""
    job_cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'on_demand_job'"
        )
    )
    job_names = {row["column_name"] for row in job_cols}
    assert {
        "user_id",
        "keyword",
        "normalized_keyword",
        "status",
        "item_count",
        "expires_at",
    } <= job_names
    constraints = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'on_demand_job'::regclass")
    )
    con_names = {row["conname"] for row in constraints}
    assert {"ck_on_demand_job_status", "ck_on_demand_job_items"} <= con_names
    item_cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'on_demand_item'"
        )
    )
    assert {
        "job_id",
        "track_id",
        "product_name",
        "source_url",
        "rating",
        "review_date",
        "summary_60",
        "source_ref",
    } <= {row["column_name"] for row in item_cols}
    indexes = asyncio.run(
        _fetch(
            "SELECT indexname FROM pg_indexes "
            "WHERE tablename IN ('on_demand_job','on_demand_item')"
        )
    )
    index_names = {row["indexname"] for row in indexes}
    assert {
        "idx_on_demand_job_user",
        "idx_on_demand_job_status",
        "idx_on_demand_item_job",
    } <= index_names
    fk_rules = asyncio.run(
        _fetch(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conrelid IN ('on_demand_job'::regclass, 'on_demand_item'::regclass) "
            "AND contype = 'f'"
        )
    )
    assert len(fk_rules) == 2
    assert {row["confdeltype"] for row in fk_rules} == {b"c"}


def test_dr053_evidence_tag_objects(migrated_db: str) -> None:
    """迁移 0009：结构化标签列、CHECK、唯一约束、索引与 CASCADE 齐备。"""
    cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'evidence_tag'"
        )
    )
    assert {
        "evidence_id",
        "tag_type",
        "value",
        "quote_60",
        "confidence",
        "method",
        "status",
        "reviewed_by",
        "reviewed_at",
    } <= {row["column_name"] for row in cols}
    constraints = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'evidence_tag'::regclass")
    )
    names = {row["conname"] for row in constraints}
    assert {
        "uq_evidence_tag_value",
        "ck_evidence_tag_type",
        "ck_evidence_tag_value_len",
        "ck_evidence_tag_quote_len",
        "ck_evidence_tag_confidence",
        "ck_evidence_tag_method",
        "ck_evidence_tag_status",
    } <= names
    indexes = asyncio.run(
        _fetch("SELECT indexname FROM pg_indexes WHERE tablename = 'evidence_tag'")
    )
    assert {"idx_evidence_tag_status_type", "idx_evidence_tag_evidence"} <= {
        row["indexname"] for row in indexes
    }
    fk_rules = asyncio.run(
        _fetch(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conrelid = 'evidence_tag'::regclass AND contype = 'f'"
        )
    )
    assert len(fk_rules) == 2
    assert {row["confdeltype"] for row in fk_rules} == {b"c", b"n"}
    processed_cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'evidence_tag_processed'"
        )
    )
    assert {"evidence_id", "status", "tag_count", "processed_at"} <= {
        row["column_name"] for row in processed_cols
    }
    processed_constraints = asyncio.run(
        _fetch(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'evidence_tag_processed'::regclass"
        )
    )
    assert "ck_evidence_tag_processed_status" in {row["conname"] for row in processed_constraints}


def test_dr054_export_share_objects(migrated_db: str) -> None:
    """迁移 0010：export_share 列、CHECK、唯一约束、索引与 CASCADE 齐备。"""
    cols = asyncio.run(
        _fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'export_share'"
        )
    )
    assert {
        "id",
        "token_hash",
        "cluster_id",
        "created_by",
        "expires_at",
        "revoked_at",
        "created_at",
    } <= {row["column_name"] for row in cols}
    constraints = asyncio.run(
        _fetch("SELECT conname FROM pg_constraint WHERE conrelid = 'export_share'::regclass")
    )
    names = {row["conname"] for row in constraints}
    assert {"uq_export_share_token_hash", "ck_export_share_expiry"} <= names
    indexes = asyncio.run(
        _fetch("SELECT indexname FROM pg_indexes WHERE tablename = 'export_share'")
    )
    assert {
        "idx_export_share_cluster_creator",
        "idx_export_share_expires",
    } <= {row["indexname"] for row in indexes}
    fk_rules = asyncio.run(
        _fetch(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conrelid = 'export_share'::regclass AND contype = 'f'"
        )
    )
    assert len(fk_rules) == 2
    assert {row["confdeltype"] for row in fk_rules} == {b"c"}
