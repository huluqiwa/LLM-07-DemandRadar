"""DR-050 实时联想：API 鉴权、限流、缓存、熔断与不写库测试。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.auth_tokens import create_access_token
from app.collector.base import FetchError
from app.config import get_settings
from app.main import app
from app.models.users import AppUser
from app.routers import live_probe as live_router


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str):
    await _truncate(migrated_db)
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session, factory
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


class FakeCache:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.counts: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        self.values[key] = value
        return True

    async def incr(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key: str, ttl: int, nx: bool = False) -> bool:
        return True


class FakeSource:
    def __init__(self, key: str, *, fail: bool = False, status: int | None = None) -> None:
        self.key = key
        self.label = key
        self.fail = fail
        self.status = status
        self.calls = 0

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        self.calls += 1
        if self.fail:
            raise FetchError("upstream", status_code=self.status)
        return [f"{seed}服务", f"{seed}平台"]


async def _user(session: AsyncSession) -> int:
    user = AppUser(email="live@example.com", password_hash="x", role="user", is_active=True)
    session.add(user)
    await session.commit()
    return int(user.id)


def _auth(user_id: int) -> dict[str, str]:
    token = create_access_token(
        user_id, "user", secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


@asynccontextmanager
async def _client(session: AsyncSession):
    async def _override_session():
        yield session

    cache = FakeCache()
    app.dependency_overrides[app_db.get_session] = _override_session
    app.dependency_overrides[live_router.get_cache_client] = lambda: cache
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, cache
    finally:
        app.dependency_overrides.clear()


async def test_live_probe_requires_login_and_rejects_pii(env: Any) -> None:
    session, _ = env
    user_id = await _user(session)
    async with _client(session) as (client, _cache):
        assert (await client.get("/api/live-probe?q=宠物殡葬")).status_code == 401
        pii = await client.get("/api/live-probe?q=person%40example.com", headers=_auth(user_id))
        assert pii.status_code == 422
        assert pii.json()["code"] == "invalid_query"


async def test_live_probe_success_cache_and_degraded(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, _ = env
    user_id = await _user(session)
    source = FakeSource("baidu")
    monkeypatch.setattr(live_router, "build_live_sources", lambda cfg: [source])
    async with _client(session) as (client, _cache):
        first = await client.get("/api/live-probe?q=宠物殡葬", headers=_auth(user_id))
        assert first.status_code == 200
        body = first.json()
        assert body["degraded"] is False
        assert body["sources"][0]["terms"] == ["宠物殡葬服务", "宠物殡葬平台"]
        assert source.calls == 1

        second = await client.get("/api/live-probe?q=宠物殡葬", headers=_auth(user_id))
        assert second.status_code == 200
        assert second.json()["cached"] is True
        assert source.calls == 1

    broken = FakeSource("baidu", fail=True)
    monkeypatch.setattr(live_router, "build_live_sources", lambda cfg: [broken])
    async with _client(session) as (client, _cache):
        failed = await client.get("/api/live-probe?q=宠物火化", headers=_auth(user_id))
        assert failed.status_code == 200
        assert failed.json()["degraded"] is True


async def test_live_probe_rate_limit_and_circuit_breaker(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, _ = env
    user_id = await _user(session)
    source = FakeSource("baidu")
    monkeypatch.setattr(live_router, "build_live_sources", lambda cfg: [source])
    async with _client(session) as (client, _cache):
        for index in range(10):
            resp = await client.get(f"/api/live-probe?q=关键词{index}", headers=_auth(user_id))
            assert resp.status_code == 200
        blocked = await client.get("/api/live-probe?q=关键词10", headers=_auth(user_id))
        assert blocked.status_code == 429

    source = FakeSource("baidu", fail=True, status=429)
    monkeypatch.setattr(live_router, "build_live_sources", lambda cfg: [source])
    async with _client(session) as (client, _cache):
        first = await client.get("/api/live-probe?q=熔断测试", headers=_auth(user_id))
        assert first.status_code == 200
        assert first.json()["degraded"] is True
        calls = source.calls
        second = await client.get("/api/live-probe?q=熔断测试二", headers=_auth(user_id))
        assert second.status_code == 200
        assert second.json()["degraded"] is True
        assert source.calls == calls
