"""DR-045 任务监控、手动补跑（backfill）与更新日志真库/API/业务场景测试。"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app import main as main_module
from app.audit import read_audit_events
from app.auth_tokens import create_access_token
from app.collector.base import PageResult, RawReviewItem
from app.config import get_settings
from app.main import app
from app.models.catalog import Category, Evidence, Product, RawReview
from app.models.tasks import DailyUpdateLog, TaskRun, TaskState
from app.models.theme import Cluster, ClusterVersion
from app.models.users import AppUser
from app.repositories.raw_review import insert_raw_reviews
from app.services import backfill as backfill_service
from app.services import task_monitor as task_monitor_service
from app.services import update_log as update_log_service
from app.tasks_config import get_tasks_config

TARGET_DATE = date(2026, 12, 20)


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, intent_term, feedback, search_log, favorite, watch, "
                    "export_log, user_session, product, category, theme, task_state, task_run, "
                    "snapshot, app_user, daily_update_log, notification_channel "
                    "RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    await _truncate(migrated_db)
    task_monitor_service._ALERT_LOGGED.clear()  # noqa: SLF001
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session, factory, tmp_path
    finally:
        task_monitor_service._ALERT_LOGGED.clear()  # noqa: SLF001
        await engine.dispose()
        await _truncate(migrated_db)


def _auth(user_id: int, role: str = "admin") -> dict[str, str]:
    token = create_access_token(
        user_id, role, secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


@asynccontextmanager
async def _client(session: AsyncSession, factory: async_sessionmaker[AsyncSession]):
    async def _override_session():
        yield session

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(main_module, "get_session_factory", lambda: factory)
        app.dependency_overrides[app_db.get_session] = _override_session
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


async def _create_user(session: AsyncSession, email: str, role: str) -> int:
    row = AppUser(
        email=email,
        password_hash="not-used-for-token-tests",
        role=role,
        is_active=True,
        failed_login_count=0,
    )
    session.add(row)
    await session.commit()
    return int(row.id)


async def _category(session: AsyncSession, code: str, name: str) -> int:
    row = Category(code=code, name=name, is_active=True)
    session.add(row)
    await session.commit()
    return int(row.id)


async def _product(session: AsyncSession, track_id: int, name: str, category_id: int) -> int:
    row = Product(
        itunes_track_id=track_id,
        name=name,
        category_id=category_id,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 22),
    )
    session.add(row)
    await session.commit()
    return int(row.id)


def _raw_item(rid: str, day: date, content: str) -> RawReviewItem:
    payload = {
        "id": {"label": rid},
        "updated": {"label": f"{day.isoformat()}T08:00:00-07:00"},
        "content": {"label": content},
        "im:rating": {"label": "2"},
        "im:version": {"label": "1.0"},
        "author": {"name": {"label": "tester"}},
    }
    return RawReviewItem(source_ref=rid, payload=payload, review_date=day)


class _FakeSource:
    source = "appstore_review"
    max_pages = 3
    request_interval_seconds = 0.0

    def __init__(self, pages: dict[tuple[int, int], Any]) -> None:
        self.pages = pages
        self.calls: list[tuple[int, int]] = []

    async def fetch_page(self, client: Any, product: Product, page: int) -> PageResult:
        self.calls.append((int(product.itunes_track_id), page))
        result = self.pages.get((int(product.itunes_track_id), page))
        if isinstance(result, Exception):
            raise result
        if result is None:
            return PageResult(page=page, items=[])
        return result


def _now_local() -> datetime:
    return datetime.now(ZoneInfo(get_settings().tz))


async def test_backfill_job_marks_env_and_normalizes_only_backfill(env: Any) -> None:
    """GWT-3：补跑按目标日过滤、raw/evidence env=backfill、只归一化本批、live 不受影响。"""
    session, factory, _tmp = env
    category_id = await _category(session, "task-cat", "记账理财")
    product_id = await _product(session, 990001, "任务测试产品", category_id)
    product = await session.get(Product, product_id)
    assert product is not None
    product.coverage_start = date(2026, 12, 21)
    product.coverage_end = date(2026, 12, 22)
    session.add(
        TaskState(
            source="appstore_review",
            cursor={"run_date": "keep"},
            fail_streak=2,
            last_success_at=datetime(2026, 12, 1, tzinfo=UTC),
            coverage_start=date(2026, 12, 21),
            coverage_end=date(2026, 12, 22),
        )
    )
    await session.commit()
    await insert_raw_reviews(
        session,
        product_id=product_id,
        items=[_raw_item("live-pending", TARGET_DATE, "live 待归一化评论")],
        env="live",
    )
    await session.commit()

    source = _FakeSource(
        {
            (990001, 1): PageResult(
                page=1,
                items=[
                    _raw_item("target-1", TARGET_DATE, "目标日评论一"),
                    _raw_item("newer-1", date(2026, 12, 21), "更新日评论"),
                ],
            ),
            (990001, 2): PageResult(
                page=2,
                items=[
                    _raw_item("older-1", date(2026, 12, 19), "更旧评论"),
                    _raw_item("target-2", TARGET_DATE, "目标日评论二"),
                ],
            ),
            (990001, 3): PageResult(page=3, items=[_raw_item("p3", TARGET_DATE, "不应拉取")]),
        }
    )
    run_id = await backfill_service.start_backfill(
        session, source="appstore_review", target_date=TARGET_DATE
    )
    original_factory = backfill_service.get_session_factory
    backfill_service.get_session_factory = lambda: factory  # type: ignore[assignment]
    try:
        await backfill_service.run_backfill_job(run_id, TARGET_DATE, source=source, client=object())
    finally:
        backfill_service.get_session_factory = original_factory  # type: ignore[assignment]

    assert (990001, 1) in source.calls and (990001, 2) in source.calls
    assert (990001, 3) not in source.calls, "遇到更旧页后不应继续翻页"
    run = await session.get(TaskRun, run_id)
    assert run is not None
    assert run.env == "backfill" and run.target_date == TARGET_DATE
    assert run.status == "success" and run.added_count == 2
    assert run.finished_at is not None
    detail = json.loads(run.error_message or "{}")
    assert detail["raw_added"] == 2 and detail["evidence_created"] == 2

    raws = (await session.execute(select(RawReview).order_by(RawReview.id))).scalars().all()
    assert {row.source_ref: row.env for row in raws} == {
        "live-pending": "live",
        "target-1": "backfill",
        "target-2": "backfill",
    }
    evidence_rows = (await session.execute(select(Evidence))).scalars().all()
    assert len(evidence_rows) == 2
    assert all(row.env == "backfill" for row in evidence_rows)
    assert {row.source_ref for row in evidence_rows} == {"target-1", "target-2"}
    assert "live-pending" not in {row.source_ref for row in evidence_rows}
    state = (
        await session.execute(select(TaskState).where(TaskState.source == "appstore_review"))
    ).scalar_one()
    await session.refresh(state)
    assert state.fail_streak == 2, "补跑不应修改 live 连续失败计数"
    assert state.cursor == {"run_date": "keep"}, "补跑不应覆盖 live 游标"
    assert state.coverage_start == TARGET_DATE, "补跑覆盖区间应同步到 task_state"
    assert state.coverage_end == date(2026, 12, 22)
    refreshed_product = await session.get(Product, product_id)
    assert refreshed_product is not None
    await session.refresh(refreshed_product)
    assert refreshed_product.coverage_start == TARGET_DATE


async def test_rerun_api_validation_duplicate_and_audit(env: Any) -> None:
    """补跑 API：仅 appstore_review、日期≤今天、202 受理、running 重复 409、写审计。"""
    session, factory, _tmp = env
    admin_id = await _create_user(session, "task-ops@example.com", "admin")
    normal_id = await _create_user(session, "task-user@example.com", "user")
    today = _now_local().date()
    fake_called: list[tuple[int, date]] = []

    async def _fake_job(run_id: int, target_date: date) -> None:
        fake_called.append((run_id, target_date))

    async with _client(session, factory) as client:
        guest = await client.get("/api/admin/tasks")
        assert guest.status_code == 401
        forbidden = await client.get("/api/admin/tasks", headers=_auth(normal_id, "user"))
        assert forbidden.status_code == 403
        assert (
            await client.post(
                "/api/admin/tasks/embedding/rerun",
                json={"date": today.isoformat()},
                headers=_auth(admin_id),
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/admin/tasks/appstore_review/rerun",
                json={"date": "2999-01-01"},
                headers=_auth(admin_id),
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/admin/tasks/appstore_review/rerun",
                json={"date": "2026/12/20"},
                headers=_auth(admin_id),
            )
        ).status_code == 422

        original_runner = backfill_service.run_backfill_job
        backfill_service.run_backfill_job = _fake_job  # type: ignore[assignment]
        try:
            started = await client.post(
                "/api/admin/tasks/appstore_review/rerun",
                json={"date": TARGET_DATE.isoformat()},
                headers=_auth(admin_id),
            )
            assert started.status_code == 202
            body = started.json()
            assert body["source"] == "appstore_review"
            assert body["date"] == TARGET_DATE.isoformat()
            run_id = int(body["task_run_id"])
            await asyncio.sleep(0)
            assert fake_called == [(run_id, TARGET_DATE)]
            duplicate = await client.post(
                "/api/admin/tasks/appstore_review/rerun",
                json={"date": TARGET_DATE.isoformat()},
                headers=_auth(admin_id),
            )
            assert duplicate.status_code == 409
            assert duplicate.json()["code"] == "backfill_in_progress"
        finally:
            backfill_service.run_backfill_job = original_runner  # type: ignore[assignment]

        run = await session.get(TaskRun, run_id)
        assert run is not None
        assert run.env == "backfill" and run.target_date == TARGET_DATE
        assert run.status == "running"
        events = [e for e in read_audit_events() if e["event"] == "task_rerun_requested"]
        assert len(events) == 1
        assert events[0]["user_id"] == admin_id
        assert "source=appstore_review" in events[0]["reason"]


async def test_task_monitor_aggregates_and_alerts(
    env: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """GWT-1/GWT-2：最近运行/耗时/失败原因截断；连续 3 次失败告警日志 + alert；backfill 不计。"""
    session, factory, _tmp = env
    admin_id = await _create_user(session, "monitor-ops@example.com", "admin")
    now = _now_local()
    session.add_all(
        [
            TaskRun(
                task_name="embed_pending",
                source="embedding",
                env="live",
                status="failed",
                started_at=now - timedelta(minutes=10),
                finished_at=now - timedelta(minutes=9),
                added_count=0,
                error_message="first failure",
            ),
            TaskRun(
                task_name="embed_pending",
                source="embedding",
                env="live",
                status="degraded",
                started_at=now - timedelta(minutes=8),
                finished_at=now - timedelta(minutes=7),
                added_count=2,
                error_message="x" * 700,
            ),
            TaskRun(
                task_name="embed_pending",
                source="embedding",
                env="live",
                status="failed",
                started_at=now - timedelta(minutes=6),
                finished_at=now - timedelta(minutes=5),
                added_count=0,
                error_message="z" * 700,
            ),
            TaskRun(
                task_name="backfill_appstore_reviews",
                source="appstore_review",
                env="backfill",
                target_date=TARGET_DATE,
                status="failed",
                started_at=now - timedelta(minutes=4),
                finished_at=now - timedelta(minutes=3),
                added_count=0,
                error_message="backfill failed",
            ),
            TaskRun(
                task_name="collect_appstore_reviews",
                source="appstore_review",
                env="live",
                status="success",
                started_at=now - timedelta(minutes=2),
                finished_at=now - timedelta(minutes=1),
                added_count=7,
            ),
        ]
    )
    session.add(
        TaskState(
            source="appstore_review",
            cursor={},
            fail_streak=0,
            last_success_at=now - timedelta(minutes=1),
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 22),
        )
    )
    await session.commit()
    async with _client(session, factory) as client:
        with caplog.at_level(logging.WARNING, logger="demand_radar.notifications"):
            resp = await client.get("/api/admin/tasks", headers=_auth(admin_id))
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == len(get_tasks_config().monitor_tasks)
        by_key = {item["key"]: item for item in data["items"]}
        embed = by_key["embed"]
        assert embed["fail_streak"] == 3 and embed["alert"] is True
        assert embed["last_run"]["status"] == "failed"
        assert embed["last_run"]["duration_ms"] == 60_000
        assert len(embed["last_run"]["error_message"]) == 500
        assert (
            "task_source_alert source=embedding task_name=embed_pending fail_streak=3"
            in caplog.text
        )
        collect = by_key["appstore_collect"]
        assert collect["last_run"]["status"] == "success"
        assert collect["last_run"]["added_count"] == 7
        assert collect["fail_streak"] == 0 and collect["alert"] is False
        assert collect["coverage_end"] == "2026-12-22"
        # backfill 失败不进入 live 连续失败/告警，但出现在最近运行列表
        assert any(
            r["env"] == "backfill" and r["target_date"] == TARGET_DATE.isoformat()
            for r in data["recent_runs"]
        )
        assert data["recent_runs"][0]["task_name"] == "collect_appstore_reviews"


async def test_update_log_generation_upsert_public_latest_and_audit(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GWT-4：更新日志 SQL 口径（排除 backfill）、upsert、公开同源、审计、权限。"""
    session, factory, _tmp = env
    admin_id = await _create_user(session, "log-ops@example.com", "admin")
    normal_id = await _create_user(session, "log-user@example.com", "user")
    category_id = await _category(session, "log-cat", "记账理财")
    product_id = await _product(session, 990002, "日志测试产品", category_id)
    now = _now_local()
    log_date = now.date()
    session.add_all(
        [
            Evidence(
                product_id=product_id,
                source="appstore_review",
                channel="app_store",
                source_ref="log-live-1",
                source_url="https://example.com/live-1",
                rating=1,
                body="live 评论一",
                summary_60="live 评论一",
                review_date=date(2026, 12, 22),
                dedup_hash="log-hash-live-1",
                env="live",
                ingested_at=now,
            ),
            Evidence(
                product_id=product_id,
                source="appstore_review",
                channel="app_store",
                source_ref="log-live-2",
                source_url="https://example.com/live-2",
                rating=2,
                body="live 评论二",
                summary_60="live 评论二",
                review_date=date(2026, 12, 21),
                dedup_hash="log-hash-live-2",
                env="live",
                ingested_at=now,
            ),
            Evidence(
                product_id=product_id,
                source="appstore_review",
                channel="app_store",
                source_ref="log-backfill-1",
                source_url="https://example.com/backfill-1",
                rating=1,
                body="backfill 评论",
                summary_60="backfill 评论",
                review_date=date(2026, 12, 23),
                dedup_hash="log-hash-backfill-1",
                env="backfill",
                ingested_at=now,
            ),
        ]
    )
    new_cluster = Cluster(title="今日新簇", status="draft", created_at=now, updated_at=now)
    old_cluster = Cluster(
        title="昨日旧簇",
        status="draft",
        created_at=now - timedelta(days=1),
        updated_at=now - timedelta(days=1),
    )
    session.add_all([new_cluster, old_cluster])
    await session.flush()
    session.add_all(
        [
            ClusterVersion(
                cluster_id=new_cluster.id,
                version=1,
                snapshot={},
                published_at=now,
            ),
            ClusterVersion(
                cluster_id=new_cluster.id,
                version=2,
                snapshot={},
                published_at=now,
            ),
            ClusterVersion(
                cluster_id=old_cluster.id,
                version=1,
                snapshot={},
                published_at=now - timedelta(days=1),
            ),
        ]
    )
    await session.commit()
    invalidated: list[str] = []

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        invalidated.append(reason)
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    async with _client(session, factory) as client:
        guest = await client.get("/api/update-log/latest")
        assert guest.status_code == 200
        assert guest.json() == {"item": None}
        assert (await client.get("/api/admin/logs")).status_code == 401
        assert (await client.post("/api/admin/logs/generate", json={})).status_code == 401
        assert (
            await client.post("/api/admin/logs/generate", json={}, headers=_auth(normal_id, "user"))
        ).status_code == 403

        generated = await client.post(
            "/api/admin/logs/generate",
            json={"date": log_date.isoformat()},
            headers=_auth(admin_id),
        )
        assert generated.status_code == 200
        item = generated.json()["item"]
        assert item["log_date"] == log_date.isoformat()
        assert item["data_cutoff"] == "2026-12-23"
        assert item["source_added"]["appstore_review"] == 2
        assert item["new_clusters"] == 1
        assert item["published_clusters"] == 1
        assert invalidated == ["update_log"]

        public = await client.get("/api/update-log/latest")
        assert public.status_code == 200
        assert public.json()["item"] == item

        # 重复生成幂等 upsert，仍只有一行
        again = await client.post(
            "/api/admin/logs/generate",
            json={"date": log_date.isoformat()},
            headers=_auth(admin_id),
        )
        assert again.status_code == 200
        total = (await session.execute(select(func.count(DailyUpdateLog.id)))).scalar_one()
        assert total == 1

        listed = await client.get("/api/admin/logs", headers=_auth(admin_id))
        assert listed.status_code == 200
        assert listed.json()["total"] == 1
        assert listed.json()["items"][0]["log_date"] == log_date.isoformat()
        assert (
            await client.get("/api/admin/logs", headers=_auth(normal_id, "user"))
        ).status_code == 403
        assert (
            await client.post(
                "/api/admin/logs/generate",
                json={"date": "2999-01-01"},
                headers=_auth(admin_id),
            )
        ).status_code == 422
        events = [e for e in read_audit_events() if e["event"] == "update_log_generated"]
        assert len(events) == 2
        assert events[0]["user_id"] == admin_id


async def test_collect_live_defaults_unchanged(env: Any) -> None:
    """回归：live 采集仍写 env=live、更新 task_state，不写 target_date。"""
    session, _factory, _tmp = env
    category_id = await _category(session, "live-cat", "记账理财")
    await _product(session, 990003, "live 产品", category_id)
    source = _FakeSource(
        {
            (990003, 1): PageResult(
                page=1, items=[_raw_item("live-1", date(2026, 12, 22), "live 评论")]
            )
        }
    )
    from app.services.collection import collect_appstore_reviews

    summary = await collect_appstore_reviews(session, source, client=object(), today=TARGET_DATE)
    assert summary.status == "success" and summary.added_count == 1
    run = await session.get(TaskRun, summary.task_run_id)
    assert run is not None
    assert run.env == "live" and run.target_date is None
    raw = (await session.execute(select(RawReview))).scalars().one()
    assert raw.env == "live"
    state = (
        await session.execute(select(TaskState).where(TaskState.source == "appstore_review"))
    ).scalar_one()
    assert state.fail_streak == 0 and state.last_success_at is not None


async def test_backfill_normalize_failure_marks_failed_and_preserves_live_state(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1/M2：归一化异常时任务必须标 failed（即使采集阶段已写 success），且不影响 live 状态。"""
    session, factory, _tmp = env
    category_id = await _category(session, "fail-cat", "记账理财")
    await _product(session, 990020, "失败测试产品", category_id)
    state = TaskState(source="appstore_review", cursor={}, fail_streak=2)
    session.add(state)
    await session.commit()
    source = _FakeSource(
        {
            (990020, 1): PageResult(
                page=1, items=[_raw_item("fail-target", TARGET_DATE, "目标日评论")]
            )
        }
    )
    run_id = await backfill_service.start_backfill(
        session, source="appstore_review", target_date=TARGET_DATE
    )

    async def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("normalize exploded")

    original_factory = backfill_service.get_session_factory
    backfill_service.get_session_factory = lambda: factory  # type: ignore[assignment]
    monkeypatch.setattr(backfill_service, "normalize_backfill_raw_ids", _boom)
    try:
        await backfill_service.run_backfill_job(run_id, TARGET_DATE, source=source, client=object())
    finally:
        backfill_service.get_session_factory = original_factory  # type: ignore[assignment]

    run = await session.get(TaskRun, run_id)
    assert run is not None
    assert run.status == "failed"
    assert run.finished_at is not None
    assert "RuntimeError" in (run.error_message or "")
    await session.refresh(state)
    assert state.fail_streak == 2, "补跑失败不得计入 live fail_streak"
    evidence_count = (await session.execute(select(func.count(Evidence.id)))).scalar_one()
    assert evidence_count == 0, "归一化失败不应留下 evidence"
    raw = (await session.execute(select(RawReview))).scalars().one()
    assert raw.env == "backfill"


async def test_stale_backfill_recovery_and_rerun(env: Any) -> None:
    """M2：超时 running 补跑标 failed，解除同日重跑阻塞；backfill 失败不计 live 告警。"""
    session, factory, _tmp = env
    admin_id = await _create_user(session, "stale-ops@example.com", "admin")
    now = _now_local()
    stale = TaskRun(
        task_name="backfill_appstore_reviews",
        source="appstore_review",
        env="backfill",
        target_date=TARGET_DATE,
        status="running",
        started_at=now - timedelta(minutes=61),
    )
    session.add_all(
        [
            stale,
            TaskState(source="appstore_review", cursor={}, fail_streak=2),
        ]
    )
    await session.commit()
    recovered = await backfill_service.recover_stale_backfill_runs(session)
    assert recovered == 1
    await session.refresh(stale)
    assert stale.status == "failed"
    assert stale.error_message == "stale_running"
    assert stale.finished_at is not None
    state = (
        await session.execute(select(TaskState).where(TaskState.source == "appstore_review"))
    ).scalar_one()
    assert state.fail_streak == 2

    new_run_id = await backfill_service.start_backfill(
        session, source="appstore_review", target_date=TARGET_DATE
    )
    assert new_run_id != stale.id
    async with _client(session, factory) as client:
        resp = await client.get("/api/admin/tasks", headers=_auth(admin_id))
        assert resp.status_code == 200
        by_key = {item["key"]: item for item in resp.json()["items"]}
        assert by_key["appstore_collect"]["fail_streak"] == 0
        assert by_key["appstore_collect"]["alert"] is False


async def test_update_log_timezone_boundary_zero_key_latest_and_cli(
    env: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """M2/m3：业务时区边界、无新增补 0、多行 latest、CLI 生成与审计。"""
    from types import SimpleNamespace

    from app import cli as cli_module
    from app.audit import read_audit_events

    session, factory, _tmp = env
    category_id = await _category(session, "tz-cat", "记账理财")
    product_id = await _product(session, 990021, "时区测试产品", category_id)
    # Asia/Shanghai 2026-12-20 00:00 == UTC 2026-12-19 16:00
    session.add_all(
        [
            Evidence(
                product_id=product_id,
                source="appstore_review",
                channel="app_store",
                source_ref="tz-before",
                source_url="https://example.com/tz-before",
                rating=1,
                body="前一日 live 评论",
                summary_60="前一日 live 评论",
                review_date=date(2026, 12, 19),
                dedup_hash="tz-hash-before",
                env="live",
                ingested_at=datetime(2026, 12, 19, 15, 59, tzinfo=UTC),
            ),
            Evidence(
                product_id=product_id,
                source="appstore_review",
                channel="app_store",
                source_ref="tz-in",
                source_url="https://example.com/tz-in",
                rating=1,
                body="当日 live 评论",
                summary_60="当日 live 评论",
                review_date=date(2026, 12, 20),
                dedup_hash="tz-hash-in",
                env="live",
                ingested_at=datetime(2026, 12, 19, 16, 1, tzinfo=UTC),
            ),
            Evidence(
                product_id=product_id,
                source="appstore_review",
                channel="app_store",
                source_ref="tz-backfill",
                source_url="https://example.com/tz-backfill",
                rating=1,
                body="当日 backfill 评论",
                summary_60="当日 backfill 评论",
                review_date=date(2026, 12, 20),
                dedup_hash="tz-hash-backfill",
                env="backfill",
                ingested_at=datetime(2026, 12, 19, 16, 2, tzinfo=UTC),
            ),
        ]
    )
    await session.commit()
    item = await update_log_service.write_daily_update_log(
        session, date(2026, 12, 20), invalidate=False
    )
    assert item.source_added["appstore_review"] == 1
    assert item.new_clusters == 0 and item.published_clusters == 0
    assert item.data_cutoff == date(2026, 12, 20)

    empty_day = await update_log_service.write_daily_update_log(
        session, date(2026, 12, 21), invalidate=False
    )
    assert empty_day.source_added["appstore_review"] == 0
    latest = await update_log_service.get_latest_update_log(session)
    assert latest is not None and latest.log_date == date(2026, 12, 21)
    # 重新生成旧日期不改变 latest
    await update_log_service.write_daily_update_log(session, date(2026, 12, 20), invalidate=False)
    latest_again = await update_log_service.get_latest_update_log(session)
    assert latest_again is not None and latest_again.log_date == date(2026, 12, 21)

    # CLI：非法日期退出码 2；正常生成输出 JSON + 写审计（role=cli）
    assert (
        await cli_module._cmd_logs(SimpleNamespace(logs_command="generate", date="2026-13-01")) == 2
    )
    invalidated: list[str] = []

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        invalidated.append(reason)
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    original_factory = cli_module.get_session_factory
    cli_module.get_session_factory = lambda: factory  # type: ignore[assignment]
    try:
        code = await cli_module._cmd_logs(
            SimpleNamespace(logs_command="generate", date="2026-12-20")
        )
    finally:
        cli_module.get_session_factory = original_factory  # type: ignore[assignment]
    assert code == 0
    assert invalidated == ["update_log"]
    output = capsys.readouterr().out.strip()
    parsed = json.loads(output.splitlines()[-1])
    assert parsed["log_date"] == "2026-12-20"
    events = [e for e in read_audit_events() if e["event"] == "update_log_generated"]
    assert events and events[-1]["role"] == "cli" and events[-1]["path"] == "cli:logs generate"


async def test_task_monitor_alert_dedupe_per_failure_run(
    env: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """告警同一最近失败运行只写一次；新增失败运行 id 变化后再次告警；partial 不重复。"""
    session, factory, _tmp = env
    admin_id = await _create_user(session, "dedupe-ops@example.com", "admin")
    now = _now_local()
    for index in range(3):
        session.add(
            TaskRun(
                task_name="embed_pending",
                source="embedding",
                env="live",
                status="failed",
                started_at=now - timedelta(minutes=10 - index),
                finished_at=now - timedelta(minutes=9 - index),
                added_count=0,
            )
        )
    await session.commit()
    async with _client(session, factory) as client:
        with caplog.at_level(logging.WARNING, logger="demand_radar.notifications"):
            first = await client.get("/api/admin/tasks", headers=_auth(admin_id))
            second = await client.get("/api/admin/tasks", headers=_auth(admin_id))
        assert first.status_code == 200 and second.status_code == 200
        alerts = [r for r in caplog.records if "task_source_alert source=embedding" in r.message]
        assert len(alerts) == 1, "同一失败运行重复查询不应重复告警"

        # 新落一条 partial（中性）不改变最近失败 id，也不重复告警
        session.add(
            TaskRun(
                task_name="embed_pending",
                source="embedding",
                env="live",
                status="partial",
                started_at=now,
                finished_at=now + timedelta(minutes=1),
                added_count=1,
            )
        )
        await session.commit()
        await client.get("/api/admin/tasks", headers=_auth(admin_id))
        alerts = [r for r in caplog.records if "task_source_alert source=embedding" in r.message]
        assert len(alerts) == 1

        # 新增第 4 条 failed（id 变化）→ 再写一次告警
        session.add(
            TaskRun(
                task_name="embed_pending",
                source="embedding",
                env="live",
                status="failed",
                started_at=now + timedelta(minutes=2),
                finished_at=now + timedelta(minutes=3),
                added_count=0,
            )
        )
        await session.commit()
        await client.get("/api/admin/tasks", headers=_auth(admin_id))
        alerts = [r for r in caplog.records if "task_source_alert source=embedding" in r.message]
        assert len(alerts) == 2


async def test_backfill_constructor_failure_marks_failed(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """补跑依赖构造异常也必须把 task_run 标 failed（不滞留 running）。"""
    session, factory, _tmp = env
    run_id = await backfill_service.start_backfill(
        session, source="appstore_review", target_date=TARGET_DATE
    )

    def _boom_source() -> Any:
        raise RuntimeError("source init failed")

    original_factory = backfill_service.get_session_factory
    backfill_service.get_session_factory = lambda: factory  # type: ignore[assignment]
    monkeypatch.setattr(backfill_service, "create_review_source", _boom_source)
    try:
        await backfill_service.run_backfill_job(run_id, TARGET_DATE)
    finally:
        backfill_service.get_session_factory = original_factory  # type: ignore[assignment]
    run = await session.get(TaskRun, run_id)
    assert run is not None
    assert run.status == "failed"
    assert run.finished_at is not None
    assert "RuntimeError" in (run.error_message or "")
