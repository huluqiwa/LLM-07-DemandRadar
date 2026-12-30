"""测试环境准备。

CI 与本地单测都不依赖真实 `.env`：这里先注入一套假的必需配置，
保证 `app.config.get_settings()` 可被调用；真实的 `.env` 只在容器内生效。

`migrated_db`（会话级）给需要真库的测试模块共用：建 `demand_radar_test` 并 upgrade 到 head。
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator

import pytest
from alembic import command
from support.db import alembic_config, recreate_database, resolve_test_dsn

from app.config import get_settings

_FAKE_ENV = {
    "LLM_API_KEY": "test-key",
    "LLM_BASE_URL": "http://llm.invalid/v1",
    "LLM_MODEL_FAST": "fast",
    "LLM_MODEL_STRONG": "strong",
    "BGE_M3_ENDPOINT": "http://embedding.invalid",
    "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "x" * 32,
}

for _k, _v in _FAKE_ENV.items():
    os.environ.setdefault(_k, _v)


@pytest.fixture(scope="session")
def migrated_db() -> Iterator[str]:
    """建空测试库并 upgrade 到 head；会话结束时恢复环境变量与配置缓存。"""
    dsn = resolve_test_dsn()
    asyncio.run(recreate_database(dsn))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    get_settings.cache_clear()
    command.upgrade(alembic_config(), "head")
    yield dsn
    if old is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = old
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_search_reference_cache() -> Iterator[None]:
    """每个用例前后清空搜索参考表与搜索日志缓冲，避免用例之间相互串数据。"""
    from app.services import public_search as search_service

    search_service.reset_reference_cache()
    search_service.reset_search_log_buffer()
    yield
    search_service.reset_reference_cache()
    search_service.reset_search_log_buffer()
