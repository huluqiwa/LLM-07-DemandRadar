"""测试用数据库工具：定位测试库、建库、执行迁移。

被 `test_migration.py` 与 `test_collector.py` 共用：统一跑在 `demand_radar_test` 库上，
每次会话开始时 DROP + CREATE，不碰业务库 `demand_radar`。
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_DB_NAME = "demand_radar_test"


def read_dotenv() -> dict[str, str]:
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


def resolve_test_dsn() -> str:
    """组装宿主可达的测试库连接串。

    优先级：
    1) `TEST_DATABASE_URL`（显式指定）
    2) 仓库 `.env` 里的 POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_HOST_PORT（本地开发）
    3) 环境变量 `DATABASE_URL`（CI 的 service 容器，localhost:5432）
    """
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    dotenv = read_dotenv()
    if dotenv.get("POSTGRES_HOST_PORT") and dotenv.get("POSTGRES_PASSWORD"):
        user = dotenv.get("POSTGRES_USER", "demandradar")
        password = dotenv["POSTGRES_PASSWORD"]
        port = dotenv["POSTGRES_HOST_PORT"]
        return f"postgresql+asyncpg://{user}:{password}@127.0.0.1:{port}/{TEST_DB_NAME}"
    base = os.environ["DATABASE_URL"]
    parts = urlsplit(base)
    return urlunsplit(parts._replace(path=f"/{TEST_DB_NAME}"))


def dsn_with_db(dsn: str, dbname: str) -> str:
    """把 SQLAlchemy 风格的 DSN 换成另一个库名的 asyncpg 连接串。"""
    parts = urlsplit(dsn.replace("postgresql+asyncpg://", "postgresql://"))
    return urlunsplit(parts._replace(path=f"/{dbname}"))


def alembic_config() -> Config:
    """指向 backend/migrations 的 Alembic 配置。"""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return cfg


async def recreate_database(dsn: str) -> None:
    """DROP + CREATE 测试库（连接 maintenance 库 postgres 执行）。"""
    admin = await asyncpg.connect(dsn_with_db(dsn, "postgres"))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await admin.close()
