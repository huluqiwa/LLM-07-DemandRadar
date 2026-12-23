"""数据表与迁移的集成测试（对应 DR-011 GWT-1 ~ GWT-4）。

需要真实 PostgreSQL（含 pgvector 扩展），CI 里由 service 容器提供；
本地直接连 compose 的 postgres（宿主端口 15432）。
测试用独立的 `demand_radar_test` 库：每次运行先 DROP 再 CREATE，不碰业务库。
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.repositories.evidence import insert_evidence

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DB_NAME = "demand_radar_test"

EXPECTED_TABLES = {
    "alembic_version",
    "app_user",
    "category",
    "cluster",
    "cluster_evidence",
    "cluster_version",
    "evidence",
    "export_log",
    "favorite",
    "feedback",
    "product",
    "raw_review",
    "search_log",
    "snapshot",
    "suggest_term",
    "task_run",
    "task_state",
    "theme",
    "user_session",
    "watch",
}


def _read_dotenv() -> dict[str, str]:
    """读取仓库根目录 .env（仅测试用，不打印值）。"""
    path = BACKEND_DIR.parent / ".env"
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def _test_dsn() -> str:
    """组装宿主可达的测试库连接串。

    优先级：
    1) `TEST_DATABASE_URL`（显式指定）
    2) 仓库 `.env` 里的 POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_HOST_PORT（本地开发）
    3) 环境变量 `DATABASE_URL`（CI 的 service 容器，localhost:5432）
    """
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    dotenv = _read_dotenv()
    if dotenv.get("POSTGRES_HOST_PORT") and dotenv.get("POSTGRES_PASSWORD"):
        user = dotenv.get("POSTGRES_USER", "demandradar")
        password = dotenv["POSTGRES_PASSWORD"]
        port = dotenv["POSTGRES_HOST_PORT"]
        return f"postgresql+asyncpg://{user}:{password}@127.0.0.1:{port}/{TEST_DB_NAME}"
    base = os.environ["DATABASE_URL"]
    parts = urlsplit(base)
    return urlunsplit(parts._replace(path=f"/{TEST_DB_NAME}"))


def _dsn_with_db(dsn: str, dbname: str) -> str:
    """把 SQLAlchemy 风格的 DSN 换成另一个库名的 asyncpg 连接串。"""
    parts = urlsplit(dsn.replace("postgresql+asyncpg://", "postgresql://"))
    return urlunsplit(parts._replace(path=f"/{dbname}"))


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return cfg


async def _recreate_database(dsn: str) -> None:
    """DROP + CREATE 测试库（连接 maintenance 库 postgres 执行）。"""
    admin = await asyncpg.connect(_dsn_with_db(dsn, "postgres"))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await admin.close()


async def _fetch(sql: str, *args: Any) -> list[asyncpg.Record]:
    """对测试库执行一条查询并返回全部行。"""
    conn = await asyncpg.connect(dsn=_dsn_with_db(_test_dsn(), TEST_DB_NAME))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def migrated_db() -> str:
    """建空测试库并 upgrade 到 head；会话结束时恢复环境变量。"""
    dsn = _test_dsn()
    asyncio.run(_recreate_database(dsn))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    get_settings.cache_clear()
    command.upgrade(_alembic_config(), "head")
    yield dsn
    if old is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = old
    get_settings.cache_clear()


def _tables() -> set[str]:
    rows = asyncio.run(_fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {row["tablename"] for row in rows}


def test_upgrade_head_on_empty_db(migrated_db: str) -> None:
    """GWT-1：空库 upgrade head 一次成功，19 张业务表 + alembic_version 齐备。"""
    assert _tables() == EXPECTED_TABLES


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


def test_alembic_check_no_drift(migrated_db: str) -> None:
    """GWT-1：模型与库一致，`alembic check` 不报漂移。"""
    command.check(_alembic_config())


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
    cfg = _alembic_config()
    command.downgrade(cfg, "base")
    assert _tables() == {"alembic_version"}
    rows = asyncio.run(_fetch("SELECT extname FROM pg_extension"))
    assert {"vector", "pg_trgm"} <= {row["extname"] for row in rows}
    # 可重复升级（清理上一用例遗留的测试数据）
    command.upgrade(cfg, "head")
    assert _tables() == EXPECTED_TABLES
