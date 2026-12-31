"""Alembic 运行环境（async 引擎）。

连接串优先级：环境变量 `DATABASE_URL` > 根目录 `.env`（经 `app.config.get_settings`）。
CI 里用 job 级环境变量指向 service 容器；本地直接读 `.env`。
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import get_settings
from app.models import Base

config = context.config

if config.config_file_name is not None:
    # 进程内跑迁移（测试 / 脚本）时不要禁用已有 logger，否则会吞掉业务日志
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

#: 由迁移里的原生 SQL 建的特殊索引（hnsw / gin / DESC 表达式），autogenerate 无法正确比对，
#: 统一排除；它们由 tests/test_migration.py 的 pg_indexes 断言兜底。
MANUAL_INDEXES = frozenset(
    {
        "idx_evidence_date",
        "idx_evidence_product",
        "idx_evidence_theme",
        "idx_evidence_unclassified",
        "idx_evidence_body_trgm",
        "idx_evidence_emb",
        "idx_cluster_status",
        "idx_cluster_title_trgm",
        "idx_task_run_monitor",
        "uq_task_run_backfill_running",
        "idx_daily_update_log_date",
    }
)


def include_object(object_, name, type_, reflected, compare_to) -> bool:  # noqa: ANN001
    """autogenerate 过滤：跳过手工索引。"""
    if type_ == "index" and name in MANUAL_INDEXES:
        return False
    return True


def _database_url() -> str:
    """真实连接串：环境变量优先，缺省读 `.env`。"""
    return os.environ.get("DATABASE_URL") or get_settings().database_url


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连库。"""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """在同步适配的连接上执行迁移（由 async 引擎的 run_sync 调入）。"""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """用 async 引擎建连接并跑迁移。"""
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _database_url()
    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """在线模式入口。"""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
