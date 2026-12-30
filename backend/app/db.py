"""数据库连接工厂。

engine 与 sessionmaker 按进程懒加载、缓存单例；连接串只来自 `settings.database_url`。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """返回进程级异步引擎（首次调用时创建；连接池参数来自配置）。"""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout_seconds,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """返回异步 session 工厂（首次调用时创建）。"""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：每个请求一个 session，退出时自动关闭。"""
    factory = get_session_factory()
    async with factory() as session:
        yield session


def reset_engine() -> None:
    """清空缓存的引擎/工厂。测试切换数据库时调用。"""
    global _engine, _session_factory
    _engine = None
    _session_factory = None
