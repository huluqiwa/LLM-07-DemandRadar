"""DR-049 监控词：CRUD/配额/审核、日批命中、失败隔离与 API 真库测试。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app import main as main_module
from app.audit import read_audit_events
from app.auth_tokens import create_access_token
from app.collector.base import FetchError
from app.config import get_settings
from app.main import app
from app.models.tasks import TaskRun
from app.models.users import AppUser, WatchHit, WatchKeyword
from app.routers import watch as watch_router
from app.services import watch_keywords as service
from app.watch_config import WatchConfig, get_watch_config


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE watch_hit, watch_keyword, app_user, task_run, task_state, "
                    "cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, product, category, theme, snapshot, "
                    "user_session, favorite, feedback, search_log, watch, export_log "
                    "RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    await _truncate(migrated_db)
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session, factory, tmp_path
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


async def _user(session: AsyncSession, email: str, *, role: str = "user") -> int:
    user = AppUser(email=email, password_hash="x", role=role, is_active=True)
    session.add(user)
    await session.commit()
    return int(user.id)


def _auth(user_id: int, role: str = "user") -> dict[str, str]:
    token = create_access_token(
        user_id, role, secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


class FakeCache:
    """内存窗口计数器，避免测试依赖真实 Redis 的跨用例残留。"""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key: str, ttl: int, nx: bool = False) -> bool:
        return True

    async def get(self, key: str) -> str | None:
        return self.counts.get(key)  # type: ignore[return-value]

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.counts[key] = value  # type: ignore[assignment]
        return True


@asynccontextmanager
async def _client(session: AsyncSession, factory: async_sessionmaker[AsyncSession]):
    async def _override_session():
        yield session

    cache = FakeCache()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(main_module, "get_session_factory", lambda: factory)
        app.dependency_overrides[app_db.get_session] = _override_session
        app.dependency_overrides[watch_router.get_cache_client] = lambda: cache
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


def _cfg(**updates: Any) -> WatchConfig:
    cfg = get_watch_config()
    return cfg.model_copy(update={"request_interval_seconds": 0.0, **updates})


class FakeWatchSource:
    label = "百度"

    def __init__(self, key: str = "baidu", *, fail: bool = False) -> None:
        self.key = key
        self.fail = fail
        self.calls: list[str] = []

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        self.calls.append(seed)
        if self.fail:
            raise FetchError("upstream down")
        return [f"{seed}软件广告", f"{seed}工具"]


async def test_api_crud_quota_and_admin_disable(env: Any) -> None:
    """GWT-1/2/4：游客 401、5 词上限、重复幂等、越权删除、后台禁用与审计。"""
    session, factory, _tmp = env
    user_id = await _user(session, "watch@example.com")
    other_id = await _user(session, "other@example.com")
    admin_id = await _user(session, "watch-admin@example.com", role="admin")

    async with _client(session, factory) as client:
        guest = await client.post("/api/watch-keywords", json={"keyword": "记账"})
        assert guest.status_code == 401

        first = await client.post(
            "/api/watch-keywords",
            json={"keyword": " 记账 广告 "},
            headers=_auth(user_id),
        )
        assert first.status_code == 201
        watch_id = first.json()["id"]
        assert first.json()["keyword"] == "记账 广告"

        duplicate = await client.post(
            "/api/watch-keywords",
            json={"keyword": "记账 广告"},
            headers=_auth(user_id),
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["id"] == watch_id

        for word in ["记账", "理财", "预算", "还款"]:
            response = await client.post(
                "/api/watch-keywords", json={"keyword": word}, headers=_auth(user_id)
            )
            assert response.status_code == 201
        too_many = await client.post(
            "/api/watch-keywords", json={"keyword": "存钱"}, headers=_auth(user_id)
        )
        assert too_many.status_code == 422
        assert too_many.json()["code"] == "watch_limit_reached"

        bad = await client.post(
            "/api/watch-keywords",
            json={"keyword": "查个人信息"},
            headers=_auth(user_id),
        )
        assert bad.status_code == 422

        own_list = await client.get("/api/watch-keywords", headers=_auth(user_id))
        assert own_list.status_code == 200
        assert own_list.json()["total"] == 5
        other_list = await client.get("/api/watch-keywords", headers=_auth(other_id))
        assert other_list.json()["total"] == 0

        # 非本人删除 204，但本人数据仍在。
        await client.delete(f"/api/watch-keywords/{watch_id}", headers=_auth(other_id))
        still_there = await client.get("/api/watch-keywords", headers=_auth(user_id))
        assert still_there.json()["total"] == 5

        forbidden_admin = await client.patch(
            f"/api/admin/watch-keywords/{watch_id}",
            json={"status": "disabled"},
            headers=_auth(user_id),
        )
        assert forbidden_admin.status_code == 403

        disabled = await client.patch(
            f"/api/admin/watch-keywords/{watch_id}",
            json={"status": "disabled"},
            headers=_auth(admin_id, "admin"),
        )
        assert disabled.status_code == 200
        assert disabled.json()["status"] == "disabled"

        deleted = await client.delete(f"/api/watch-keywords/{watch_id}", headers=_auth(user_id))
        assert deleted.status_code == 204
        after = await client.get("/api/watch-keywords", headers=_auth(user_id))
        assert after.json()["total"] == 4

    events = {item["event"] for item in read_audit_events()}
    assert {"watch_added", "watch_deleted", "watch_disabled"} <= events


async def test_collect_hits_merge_sources_and_preserve_first_seen(env: Any) -> None:
    """GWT-3：跨源同词各留一行；二次采集更新 last_seen/seen_count，不覆盖 first_seen。"""
    session, _, _ = env
    user_id = await _user(session, "collect@example.com")
    word = WatchKeyword(user_id=user_id, keyword="记账", normalized_keyword="记账")
    session.add(word)
    await session.commit()

    today = date.today()
    first = await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu"), FakeWatchSource("360")],
        client=object(),
        fetched_date=today,
        trace_id="watch-trace",
        config=_cfg(),
    )
    assert first.status == "success"
    assert first.new_hits == 2
    assert first.task_run_id is not None
    rows = (await session.execute(select(WatchHit))).scalars().all()
    assert len(rows) == 4  # 两个 source × 两个词；同词不同源各留一行
    assert {row.source for row in rows} == {"baidu", "360"}
    hit = next(row for row in rows if row.source == "baidu")
    hit_id = int(hit.id)
    assert hit.first_seen == today
    assert hit.last_seen == today

    second = await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu")],
        client=object(),
        fetched_date=today + timedelta(days=1),
        config=_cfg(),
    )
    assert second.new_hits == 0
    session.expire_all()
    refreshed = (await session.execute(select(WatchHit).where(WatchHit.id == hit_id))).scalar_one()
    assert refreshed.first_seen == today
    assert refreshed.last_seen == today + timedelta(days=1)
    assert refreshed.seen_count == 2

    # 同日重跑不应重复累计 seen_count。
    await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu")],
        client=object(),
        fetched_date=today + timedelta(days=1),
        config=_cfg(),
    )
    session.expire_all()
    again = (await session.execute(select(WatchHit).where(WatchHit.id == hit_id))).scalar_one()
    assert again.seen_count == 2

    # 回跑更早业务日时 first_seen 取最早，seen_count 不重复累加。
    await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu")],
        client=object(),
        fetched_date=today - timedelta(days=2),
        config=_cfg(),
    )
    session.expire_all()
    earlier = (await session.execute(select(WatchHit).where(WatchHit.id == hit_id))).scalar_one()
    assert earlier.first_seen == today - timedelta(days=2)
    assert earlier.last_seen == today + timedelta(days=1)
    assert earlier.seen_count == 2


async def test_collect_source_failure_and_disabled_words(env: Any) -> None:
    """GWT-5：单源失败 partial、全失败 degraded；disabled 词不采集。"""
    session, _, _ = env
    user_id = await _user(session, "fail@example.com")
    active = WatchKeyword(user_id=user_id, keyword="记账", normalized_keyword="记账")
    disabled = WatchKeyword(
        user_id=user_id,
        keyword="理财",
        normalized_keyword="理财",
        status="disabled",
    )
    session.add_all([active, disabled])
    await session.commit()

    partial = await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu"), FakeWatchSource("360", fail=True)],
        client=object(),
        fetched_date=date.today(),
        config=_cfg(),
    )
    assert partial.status == "partial"
    assert partial.keywords_total == 1

    degraded = await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu", fail=True)],
        client=object(),
        fetched_date=date.today(),
        config=_cfg(),
    )
    assert degraded.status == "degraded"


async def test_no_active_words_creates_no_task(env: Any) -> None:
    """无活跃监控词时不创建空任务。"""
    session, _, _ = env
    summary = await service.collect_watch_keywords(
        session,
        [FakeWatchSource("baidu")],
        client=object(),
        fetched_date=date.today(),
        config=_cfg(),
    )
    assert summary.task_run_id is None
    assert summary.keywords_total == 0
    assert (await session.execute(select(func.count(TaskRun.id)))).scalar_one() == 0


async def test_account_deletion_cascades_watch_rows(env: Any) -> None:
    """GWT-6：删除用户时监控词/命中级联清除。"""
    session, _, _ = env
    user_id = await _user(session, "cascade@example.com")
    word = WatchKeyword(user_id=user_id, keyword="记账", normalized_keyword="记账")
    session.add(word)
    await session.commit()
    session.add(
        WatchHit(
            watch_id=int(word.id),
            source="baidu",
            term="记账软件广告",
            normalized_term="记账软件广告",
            first_seen=date.today(),
            last_seen=date.today(),
        )
    )
    await session.commit()

    # 直接删除 app_user，验证数据库 ON DELETE CASCADE（服务层同样走这条路径）。
    await session.execute(delete(AppUser).where(AppUser.id == user_id))
    await session.commit()
    assert (await session.execute(select(func.count(WatchKeyword.id)))).scalar_one() == 0
    assert (await session.execute(select(func.count(WatchHit.id)))).scalar_one() == 0


async def test_daily_write_quota_counts_create_and_delete(env: Any) -> None:
    """GWT-1：每日 10 次写操作（新增+删除）后第 11 次 429，删除不能绕过配额。"""
    session, factory, _tmp = env
    user_id = await _user(session, "quota@example.com")
    async with _client(session, factory) as client:
        for index in range(5):
            created = await client.post(
                "/api/watch-keywords",
                json={"keyword": f"配额词{index}"},
                headers=_auth(user_id),
            )
            assert created.status_code == 201
            deleted = await client.delete(
                f"/api/watch-keywords/{created.json()['id']}", headers=_auth(user_id)
            )
            assert deleted.status_code == 204
        blocked = await client.post(
            "/api/watch-keywords", json={"keyword": "再试一次"}, headers=_auth(user_id)
        )
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "watch_rate_limited"


async def test_deleted_word_during_collection_does_not_fail_batch(env: Any) -> None:
    """GWT-5：选中词后用户删除它，FK 冲突只跳过该词，不把整批标 failed。"""
    session, factory, _tmp = env
    user_id = await _user(session, "deleted@example.com")
    word = WatchKeyword(user_id=user_id, keyword="记账", normalized_keyword="记账")
    session.add(word)
    await session.commit()
    watch_id = int(word.id)

    class DeleteDuringFetch(FakeWatchSource):
        async def fetch_seed(self, client: Any, seed: str) -> list[str]:
            async with factory() as other:
                await other.execute(delete(WatchKeyword).where(WatchKeyword.id == watch_id))
                await other.commit()
            return [f"{seed}软件广告"]

    summary = await service.collect_watch_keywords(
        session,
        [DeleteDuringFetch("baidu")],
        client=object(),
        fetched_date=date.today(),
        config=_cfg(),
    )
    assert summary.status == "success"
    assert summary.new_hits == 0
    run = await session.get(TaskRun, summary.task_run_id)
    assert run is not None and run.status == "success"


async def test_idempotency_key_conflict_and_replay(env: Any) -> None:
    """同一 Idempotency-Key 同词重放 200；不同词 409。"""
    session, factory, _tmp = env
    user_id = await _user(session, "idem@example.com")
    headers = {**_auth(user_id), "Idempotency-Key": "idem-key-00000001"}
    async with _client(session, factory) as client:
        first = await client.post("/api/watch-keywords", json={"keyword": "记账"}, headers=headers)
        assert first.status_code == 201
        replay = await client.post("/api/watch-keywords", json={"keyword": "记账"}, headers=headers)
        assert replay.status_code == 200
        conflict = await client.post(
            "/api/watch-keywords", json={"keyword": "理财"}, headers=headers
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"
