"""DR-051 异步补采：任务执行、摘要、配额、owner 与 API 测试。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.auth_tokens import create_access_token
from app.collector.base import PageResult, RawReviewItem
from app.config import get_settings
from app.main import app
from app.models.tasks import TaskRun
from app.models.users import AppUser, OnDemandItem, OnDemandJob
from app.on_demand_config import OnDemandConfig, get_on_demand_config
from app.routers import on_demand as on_demand_router
from app.services import on_demand as service


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE on_demand_item, on_demand_job, app_user, task_run "
                    "RESTART IDENTITY CASCADE"
                )
            )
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


async def _user(session: AsyncSession, email: str) -> int:
    user = AppUser(email=email, password_hash="x", role="user", is_active=True)
    session.add(user)
    await session.commit()
    return int(user.id)


def _cfg(**updates: Any) -> OnDemandConfig:
    return get_on_demand_config().model_copy(update=updates)


def _auth(user_id: int) -> dict[str, str]:
    token = create_access_token(
        user_id, "user", secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


@asynccontextmanager
async def _client(session: AsyncSession, monkeypatch: pytest.MonkeyPatch):
    async def _override_session():
        yield session

    monkeypatch.setattr(on_demand_router.service, "schedule_on_demand_job", lambda job_id: None)
    app.dependency_overrides[app_db.get_session] = _override_session
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


class FakeSource:
    def __init__(self, settings: Any) -> None:
        self.settings = settings

    async def fetch_track_page(self, client: Any, track_id: int, page: int) -> PageResult:
        return PageResult(
            page=page,
            items=[
                RawReviewItem(
                    source_ref=f"ref-{track_id}",
                    payload={
                        "content": {"label": "  这是  一条很长的评论 " + "内容" * 40},
                        "im:rating": {"label": "2"},
                    },
                    review_date=date.today(),
                )
            ],
        )


async def _search(client: Any, term: str, settings: Any, *, limit: int) -> list[dict[str, Any]]:
    return [{"track_id": 1001, "name": "测试 App", "view_url": "https://example.test/app"}]


async def test_create_and_run_job_staging_summary(env: Any) -> None:
    """任务执行后写临时摘要，不写核心表；摘要 ≤60 且只给本人。"""
    session, factory = env
    user_id = await _user(session, "ondemand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="共享文档")
    assert row.status == "queued"
    await service.run_on_demand_job(
        row.id,
        session_factory=factory,
        search_func=_search,
        source_factory=FakeSource,
    )
    saved = await service.get_on_demand_job(session, user_id=user_id, job_id=row.id)
    assert saved.status == "success"
    assert saved.item_count == 1
    assert len(saved.items) == 1
    assert len(saved.items[0].summary_60) <= 60
    assert saved.items[0].product_name == "测试 App"
    assert saved.items[0].source_url == "https://example.test/app"
    assert saved.items[0].rating == 2
    assert (await session.execute(select(func.count(OnDemandItem.id)))).scalar_one() == 1


async def test_owner_and_expired_job_are_hidden(env: Any) -> None:
    """非本人/过期任务 404。"""
    session, _ = env
    owner = await _user(session, "owner@example.com")
    other = await _user(session, "other@example.com")
    row = await service.create_on_demand_job(session, user_id=owner, raw_keyword="共享文档")
    with pytest.raises(service.OnDemandNotFoundError):
        await service.get_on_demand_job(session, user_id=other, job_id=row.id)
    job = await session.get(OnDemandJob, row.id)
    assert job is not None
    job.expires_at = job.expires_at - timedelta(days=30)
    await session.commit()
    with pytest.raises(service.OnDemandNotFoundError):
        await service.get_on_demand_job(session, user_id=owner, job_id=row.id)


async def test_active_job_quota(env: Any) -> None:
    """每用户同时只允许一个 queued/running 任务。"""
    session, _ = env
    user_id = await _user(session, "quota-on-demand@example.com")
    await service.create_on_demand_job(session, user_id=user_id, raw_keyword="共享文档")
    with pytest.raises(service.OnDemandLimitError):
        await service.create_on_demand_job(session, user_id=user_id, raw_keyword="共享表格")


async def test_api_create_poll_and_owner(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """POST 202 + GET 本人；游客 401、他人 404、PII 422。"""
    session, _factory = env
    user_id = await _user(session, "api-on-demand@example.com")
    other_id = await _user(session, "api-other@example.com")
    async with _client(session, monkeypatch) as client:
        assert (
            await client.post("/api/on-demand-jobs", json={"keyword": "共享文档"})
        ).status_code == 401
        created = await client.post(
            "/api/on-demand-jobs", json={"keyword": "共享文档"}, headers=_auth(user_id)
        )
        assert created.status_code == 202
        job_id = created.json()["id"]
        got = await client.get(f"/api/on-demand-jobs/{job_id}", headers=_auth(user_id))
        assert got.status_code == 200
        assert got.json()["status"] == "queued"
        other = await client.get(f"/api/on-demand-jobs/{job_id}", headers=_auth(other_id))
        assert other.status_code == 404
        pii = await client.post(
            "/api/on-demand-jobs", json={"keyword": "a@b.com"}, headers=_auth(user_id)
        )
        assert pii.status_code == 422


async def test_account_delete_cascades_on_demand(env: Any) -> None:
    """DR-051：删除用户时任务/临时证据级联清除。"""
    session, _ = env
    user_id = await _user(session, "cascade-on-demand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="共享文档")
    session.add(
        OnDemandItem(
            job_id=row.id,
            track_id=1,
            product_name="测试",
            source_url="https://example.test/app",
            rating=2,
            review_date=date.today(),
            summary_60="摘要",
            source_ref="r1",
        )
    )
    await session.commit()
    await session.execute(delete(AppUser).where(AppUser.id == user_id))
    await session.commit()
    assert (await session.execute(select(func.count(OnDemandJob.id)))).scalar_one() == 0
    assert (await session.execute(select(func.count(OnDemandItem.id)))).scalar_one() == 0


async def test_empty_feed_is_success_with_zero_items(env: Any) -> None:
    """正常“没搜到/无评论”是 success 0 条，不进入失败告警。"""
    session, factory = env
    user_id = await _user(session, "empty-on-demand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="空结果")

    class EmptySource:
        def __init__(self, settings: Any) -> None:
            pass

        async def fetch_track_page(self, client: Any, track_id: int, page: int) -> PageResult:
            return PageResult(page=page, items=[])

    await service.run_on_demand_job(
        row.id,
        session_factory=factory,
        search_func=_search,
        source_factory=EmptySource,
    )
    saved = await service.get_on_demand_job(session, user_id=user_id, job_id=row.id)
    assert saved.status == "success"
    assert saved.item_count == 0


async def test_stale_queued_and_running_recovery_closes_task(env: Any) -> None:
    """queued/running 超时被标 failed，并关闭对应 TaskRun，避免配额僵尸。"""
    session, _ = env
    user_id = await _user(session, "stale-on-demand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="僵尸任务")
    job = await session.get(OnDemandJob, row.id)
    assert job is not None
    job.created_at = job.created_at - timedelta(minutes=30)
    job.status = "running"
    job.started_at = job.created_at
    session.add(
        TaskRun(
            task_name=service.TASK_ON_DEMAND,
            source=service.ON_DEMAND_SOURCE,
            status="running",
            trace_id=f"ondemand:{job.id}",
        )
    )
    await session.commit()

    recovered = await service.get_on_demand_job(
        session, user_id=user_id, job_id=row.id, config=_cfg(stale_minutes=15)
    )
    assert recovered.status == "failed"
    run = (
        await session.execute(select(TaskRun).where(TaskRun.trace_id == f"ondemand:{row.id}"))
    ).scalar_one()
    assert run.status == "failed"


async def test_global_quota_uses_config(env: Any) -> None:
    """全局并发上限按配置生效，第二个用户被 429。"""
    session, _ = env
    first = await _user(session, "global-one@example.com")
    second = await _user(session, "global-two@example.com")
    cfg = _cfg(max_global_jobs=1)
    await service.create_on_demand_job(session, user_id=first, raw_keyword="共享文档", config=cfg)
    with pytest.raises(service.OnDemandLimitError):
        await service.create_on_demand_job(
            session, user_id=second, raw_keyword="共享表格", config=cfg
        )


async def test_daily_quota_counts_existing_jobs(env: Any) -> None:
    """每日 3 次按创建数计算，历史 success 也计数。"""
    session, _ = env
    user_id = await _user(session, "daily-on-demand@example.com")
    cfg = _cfg(daily_jobs_per_user=3, max_active_jobs_per_user=3)
    for index in range(3):
        row = await service.create_on_demand_job(
            session, user_id=user_id, raw_keyword=f"每日词{index}", config=cfg
        )
        job = await session.get(OnDemandJob, row.id)
        assert job is not None
        job.status = "success"
        await session.commit()
    with pytest.raises(service.OnDemandLimitError):
        await service.create_on_demand_job(
            session, user_id=user_id, raw_keyword="超限词", config=cfg
        )


async def test_job_does_not_write_core_tables(env: Any) -> None:
    """补采只写临时表，不写 raw_review/evidence/suggest_term/demand_probe。"""
    session, factory = env
    user_id = await _user(session, "isolation-on-demand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="隔离测试")
    await service.run_on_demand_job(
        row.id, session_factory=factory, search_func=_search, source_factory=FakeSource
    )
    for table in ("raw_review", "evidence", "suggest_term", "demand_probe"):
        count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        assert int(count) == 0


async def test_partial_and_failed_status(env: Any) -> None:
    """部分 App 失败 → partial；全部失败 → failed，TaskRun 同步失败。"""
    session, factory = env
    user_id = await _user(session, "partial-on-demand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="部分失败")

    async def _two_apps(
        client: Any, term: str, settings: Any, *, limit: int
    ) -> list[dict[str, Any]]:
        return [
            {"track_id": 1, "name": "成功 App", "view_url": "https://example.test/1"},
            {"track_id": 2, "name": "失败 App", "view_url": "https://example.test/2"},
        ]

    class MixedSource:
        def __init__(self, settings: Any) -> None:
            pass

        async def fetch_track_page(self, client: Any, track_id: int, page: int) -> PageResult:
            if track_id == 2:
                from app.collector.base import FetchError

                raise FetchError("boom")
            return await FakeSource(None).fetch_track_page(client, track_id, page)

    await service.run_on_demand_job(
        row.id, session_factory=factory, search_func=_two_apps, source_factory=MixedSource
    )
    saved = await service.get_on_demand_job(session, user_id=user_id, job_id=row.id)
    assert saved.status == "partial"
    assert saved.item_count == 1


async def test_disabled_config_rejects_create(env: Any) -> None:
    """配置关闭时创建任务直接 503 错误。"""
    session, _ = env
    user_id = await _user(session, "disabled-on-demand@example.com")
    with pytest.raises(service.OnDemandDisabledError):
        await service.create_on_demand_job(
            session, user_id=user_id, raw_keyword="共享文档", config=_cfg(enabled=False)
        )


async def test_all_apps_failed_status(env: Any) -> None:
    """全部 App 抓取失败 → failed，TaskRun 同步失败。"""
    session, factory = env
    user_id = await _user(session, "failed-on-demand@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="全失败")

    class FailSource:
        def __init__(self, settings: Any) -> None:
            pass

        async def fetch_track_page(self, client: Any, track_id: int, page: int) -> PageResult:
            from app.collector.base import FetchError

            raise FetchError("boom")

    await service.run_on_demand_job(
        row.id, session_factory=factory, search_func=_search, source_factory=FailSource
    )
    saved = await service.get_on_demand_job(session, user_id=user_id, job_id=row.id)
    assert saved.status == "failed"
    run = (
        await session.execute(select(TaskRun).where(TaskRun.trace_id == f"ondemand:{row.id}"))
    ).scalar_one()
    assert run.status == "failed"


async def test_empty_feed_fetch_error_still_success_with_detail(env: Any) -> None:
    """真实空 feed 文案被 single-flight 识别为 empty_feeds，详情写入但不判 failed。"""
    session, factory = env
    user_id = await _user(session, "empty-feed@example.com")
    row = await service.create_on_demand_job(session, user_id=user_id, raw_keyword="空 feed")

    class EmptyFeedSource:
        def __init__(self, settings: Any) -> None:
            pass

        async def fetch_track_page(self, client: Any, track_id: int, page: int) -> PageResult:
            from app.collector.base import FetchError

            raise FetchError("empty review feed on page 1")

    await service.run_on_demand_job(
        row.id, session_factory=factory, search_func=_search, source_factory=EmptyFeedSource
    )
    saved = await service.get_on_demand_job(session, user_id=user_id, job_id=row.id)
    assert saved.status == "success"
    assert saved.item_count == 0
    assert saved.error_message is not None and "empty_feeds" in saved.error_message
