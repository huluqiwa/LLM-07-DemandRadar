"""依赖探活。

三项依赖各自独立探活，任一项失败不影响其它项的报告——这样 `/healthz` 能直接指出是谁挂了，
而不是笼统返回一个 503（见 DR-001 GWT-1 / GWT-2）。
"""

from __future__ import annotations

import asyncio

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings

PROBE_TIMEOUT_SECONDS = 3.0


async def check_db() -> str:
    """数据库探活：建一次短连接执行 select 1。"""
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            await asyncio.wait_for(conn.execute(text("select 1")), PROBE_TIMEOUT_SECONDS)
        return "ok"
    finally:
        await engine.dispose()


async def check_redis() -> str:
    """Redis 探活：PING。"""
    from redis.asyncio import Redis

    settings = get_settings()
    client = Redis.from_url(settings.redis_url)
    try:
        await asyncio.wait_for(client.ping(), PROBE_TIMEOUT_SECONDS)
        return "ok"
    finally:
        await client.aclose()


async def check_embedding() -> str:
    """嵌入服务探活：TEI 的 /health。"""
    settings = get_settings()
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_SECONDS) as client:
        resp = await client.get(settings.bge_m3_endpoint.rstrip("/") + "/health")
        resp.raise_for_status()
        return "ok"


#: 探活函数表。测试直接替换这里的值即可模拟单点故障。
PROBES: dict[str, object] = {
    "db": check_db,
    "redis": check_redis,
    "embedding": check_embedding,
}


async def collect_health() -> tuple[dict[str, str], bool]:
    """并发探活，返回 (各项状态, 是否全部健康)。单点异常只影响自己那一项。"""
    names = list(PROBES)
    results = await asyncio.gather(
        *[asyncio.wait_for(_run(PROBES[name]), PROBE_TIMEOUT_SECONDS + 1) for name in names],
        return_exceptions=True,
    )
    detail: dict[str, str] = {}
    for name, result in zip(names, results, strict=True):
        if isinstance(result, BaseException):
            detail[name] = "error"
        else:
            detail[name] = str(result)
    return detail, all(v == "ok" for v in detail.values())


async def _run(probe: object) -> str:
    """统一把探活函数收敛成 Awaitable[str]。"""
    return await probe()  # type: ignore[operator]
