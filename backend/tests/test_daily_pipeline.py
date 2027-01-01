"""DR-046 每日流水线：八步编排、失败停止、续跑与 scheduler 判重。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.collector.base import FetchError, PageResult, RawReviewItem
from app.config import get_settings
from app.models.catalog import Category, DemandProbe, Evidence, Product, SuggestTerm
from app.models.tasks import DailyUpdateLog, TaskRun
from app.models.theme import Theme
from app.models.users import AppUser, WatchHit, WatchKeyword
from app.services import (
    daily_pipeline,
)
from app.services import (
    evidence as evidence_service,
)
from app.services import product_refresh as product_refresh_service
from app.services import suggest as suggest_service
from app.services import (
    update_log as update_log_service,
)
from app.services.daily_pipeline import (
    DailyContext,
    DailyRunSummary,
    claim_daily_job,
    ensure_daily_job,
    execute_daily_pipeline,
    fail_daily_job,
    run_daily_manual,
)


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, intent_term, feedback, search_log, favorite, watch, "
                    "export_log, user_session, product, category, theme, task_state, task_run, "
                    "snapshot, app_user, daily_update_log, notification_channel, suggest_term "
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
            yield session, factory
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


def _raw_item(rid: str, content: str, day: date) -> RawReviewItem:
    return RawReviewItem(
        source_ref=rid,
        payload={
            "id": {"label": rid},
            "updated": {"label": f"{day.isoformat()}T08:00:00-07:00"},
            "content": {"label": content},
            "im:rating": {"label": "1"},
            "im:version": {"label": "1.0"},
            "author": {"name": {"label": "tester"}},
        },
        review_date=day,
    )


class _FakeResponse:
    status_code = 200

    def __init__(self, payload: Any) -> None:
        self._payload = payload

    def json(self) -> Any:
        return self._payload


class _FakeHttp:
    def __init__(self, track_id: int, day: date) -> None:
        self.track_id = track_id
        self.day = day

    async def get(self, url: str, headers: dict[str, str] | None = None) -> _FakeResponse:
        if "lookup" in url:
            return _FakeResponse(
                {
                    "results": [
                        {
                            "trackId": self.track_id,
                            "trackName": "每日测试产品",
                            "averageUserRating": 4.6,
                            "userRatingCount": 888,
                            "version": "2.0",
                            "currentVersionReleaseDate": f"{self.day.isoformat()}T00:00:00Z",
                        }
                    ]
                }
            )
        return _FakeResponse({"g": [{"q": "联想词甲"}, {"q": "联想词乙"}]})

    async def aclose(self) -> None:
        pass


class _FakeReviewSource:
    source = "appstore_review"
    max_pages = 1
    request_interval_seconds = 0.0

    def __init__(self, item: RawReviewItem) -> None:
        self.item = item

    async def fetch_page(self, client: Any, product: Product, page: int) -> PageResult:
        return PageResult(page=page, items=[self.item] if page == 1 else [])


class _FakeSuggestSource:
    source = "suggest_baidu"
    request_interval_seconds = 0.0
    max_results_per_seed = 2

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        return ["联想词甲", "联想词乙"]


class _FakeDemandSource:
    """需求探针假源：每个模板返回同一条可清洗需求句。"""

    key = "baidu"
    label = "百度"

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        return [f"{seed}记录单词"]


class _FakeWatchSource:
    """监控词假源：按种子返回一条可清洗命中。"""

    key = "baidu"
    label = "百度"

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        return [f"{seed}软件广告"]


class _BrokenWatchSource:
    """监控词假源：抛非 FetchError，验证日批隔离。"""

    key = "baidu"
    label = "百度"

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        raise RuntimeError("watch boom")


class _FakeEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.01] * 1024 for _ in texts]

    async def aclose(self) -> None:
        pass


def _business_date() -> date:
    return datetime.now(ZoneInfo(get_settings().tz)).date()


async def _seed(session: Any, *, track_id: int, day: date) -> tuple[int, int, int]:
    category = Category(code="daily-cat", name="每日品类", is_active=True)
    session.add(category)
    await session.flush()
    product = Product(
        itunes_track_id=track_id,
        name="每日测试产品",
        category_id=category.id,
        coverage_start=day - timedelta(days=2),
        coverage_end=day,
    )
    theme = Theme(
        code="daily_theme",
        name="每日测试主题",
        keywords=["测试抱怨"],
        priority=50,
        is_active=True,
    )
    session.add_all([product, theme])
    await session.commit()
    return int(category.id), int(product.id), int(theme.id)


def _context(track_id: int, day: date, product: Product) -> DailyContext:
    return DailyContext(
        review_source=_FakeReviewSource(_raw_item("daily-raw-1", "测试抱怨 内容", day)),
        suggest_source=_FakeSuggestSource(),
        http_client=_FakeHttp(track_id, day),
        suggest_client=_FakeHttp(track_id, day),
        embedder=_FakeEmbedder(),
        demand_sources=[],
        watch_sources=[],
    )


async def test_daily_pipeline_runs_eight_steps(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """GWT-1：八步按序执行，父任务 success，各步数据/子任务留存。"""
    session, _factory = env
    day = _business_date()
    _cat, _product_id, _theme_id = await _seed(session, track_id=991001, day=day)
    product = (await session.execute(select(Product))).scalars().one()
    product_id = int(product.id)
    context = _context(991001, day, product)

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    parent, created = await ensure_daily_job(session, day, source="cli", trigger="cli")
    assert created is True
    summary = await execute_daily_pipeline(session, int(parent.id), context=context)

    assert summary.status == "success"
    assert [step["name"] for step in summary.steps] == list(
        (
            "refresh_products",
            "collect_reviews",
            "collect_suggest",
            "normalize_and_dedup",
            "embed_pending",
            "classify_themes",
            "cluster_and_metrics",
            "write_daily_log",
        )
    )
    assert all(step["status"] == "success" for step in summary.steps)
    refreshed = await session.get(Product, product_id)
    assert refreshed is not None
    await session.refresh(refreshed)
    assert float(refreshed.avg_rating or 0) == 4.6
    assert refreshed.rating_count == 888
    evidence_count = (await session.execute(select(func.count(Evidence.id)))).scalar_one()
    assert evidence_count == 1
    suggest_count = (await session.execute(select(func.count(SuggestTerm.id)))).scalar_one()
    # 3 个种子（品类名 + 主题名 + 关键词）× 2 条联想词，按 (source, term, seed, date) 各存一行。
    assert suggest_count == 6
    parent_after = await session.get(TaskRun, parent.id)
    assert parent_after is not None
    await session.refresh(parent_after)
    assert parent_after.status == "success"
    assert parent_after.finished_at is not None
    child_runs = (
        await session.execute(
            select(func.count(TaskRun.id)).where(TaskRun.task_name != "daily_collect")
        )
    ).scalar_one()
    # refresh/collect/suggest/normalize/embed/classify（6）+ 归簇与指标（2）+ 更新日志（1）。
    assert child_runs == 9


async def test_daily_pipeline_runs_demand_probe_inside_suggest_step(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GWT-5：需求探针并入 collect_suggest 步骤，不新增第 9 步，子任务与聚合都留痕。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991101, day=day)
    product = (await session.execute(select(Product))).scalars().one()
    context = _context(991101, day, product)
    context.demand_sources = [_FakeDemandSource()]

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    summary = await execute_daily_pipeline(session, int(parent.id), context=context)

    assert summary.status == "success"
    assert len(summary.steps) == 8
    suggest_step = next(step for step in summary.steps if step["name"] == "collect_suggest")
    assert suggest_step["status"] == "success"
    assert len(suggest_step["task_run_ids"]) == 2
    assert suggest_step["detail"]["demand"]["status"] == "success"
    assert suggest_step["detail"]["demand"]["templates_total"] == 3
    assert suggest_step["detail"]["demand"]["raw_added"] == 3

    demand_runs = (
        (await session.execute(select(TaskRun).where(TaskRun.task_name == "collect_demand_probe")))
        .scalars()
        .all()
    )
    assert len(demand_runs) == 1
    assert demand_runs[0].source == "demand_probe"
    assert demand_runs[0].trace_id
    probes = (await session.execute(select(DemandProbe))).scalars().all()
    assert len(probes) == 1
    assert probes[0].term == "记录单词"
    assert probes[0].source_count == 1
    update_log = (await session.execute(select(DailyUpdateLog))).scalars().one()
    # DR-046 的 suggest_baidu 与 DR-048 的 baidu 是两类原始联想，更新日志分别计数。
    assert update_log.source_added.get("suggest_baidu") == 6
    assert update_log.source_added.get("baidu") == 3


async def test_daily_pipeline_runs_watch_keywords_inside_suggest_step(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DR-049：监控词并入 collect_suggest，命中落 watch_hit，不改变主步骤状态。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991201, day=day)
    product = (await session.execute(select(Product))).scalars().one()
    user = AppUser(email="daily-watch@example.com", password_hash="x", role="user", is_active=True)
    session.add(user)
    await session.flush()
    session.add(
        WatchKeyword(
            user_id=int(user.id),
            keyword="记账",
            normalized_keyword="记账",
            status="active",
        )
    )
    await session.commit()
    context = _context(991201, day, product)
    context.watch_sources = [_FakeWatchSource()]

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    summary = await execute_daily_pipeline(session, int(parent.id), context=context)

    assert summary.status == "success"
    suggest_step = next(step for step in summary.steps if step["name"] == "collect_suggest")
    assert suggest_step["status"] == "success"
    assert suggest_step["detail"]["watch"]["status"] == "success"
    assert suggest_step["detail"]["watch"]["new_hits"] == 1
    watch_runs = (
        (
            await session.execute(
                select(TaskRun).where(TaskRun.task_name == "collect_watch_keywords")
            )
        )
        .scalars()
        .all()
    )
    assert len(watch_runs) == 1
    assert watch_runs[0].trace_id
    hits = (await session.execute(select(WatchHit))).scalars().all()
    assert len(hits) == 1
    assert hits[0].term == "记账软件广告"


async def test_daily_pipeline_failure_stops_following_steps(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GWT-2：第 4 步失败后第 5–8 步不执行，父任务 failed，前 3 步保留。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991002, day=day)
    product = (await session.execute(select(Product))).scalars().one()
    context = _context(991002, day, product)

    async def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("normalize failed")

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    monkeypatch.setattr(evidence_service, "normalize_pending", _boom)
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    summary = await execute_daily_pipeline(session, int(parent.id), context=context)
    assert summary.status == "failed"
    names = [step["name"] for step in summary.steps]
    assert names == [
        "refresh_products",
        "collect_reviews",
        "collect_suggest",
        "normalize_and_dedup",
    ]
    assert summary.steps[-1]["status"] == "failed"
    assert "RuntimeError" in summary.steps[-1]["error"]
    parent_after = await session.get(TaskRun, parent.id)
    assert parent_after is not None
    await session.refresh(parent_after)
    assert parent_after.status == "failed"
    # 前 3 步结果保留（raw/suggest 已落库）
    assert (await session.execute(select(func.count(SuggestTerm.id)))).scalar_one() == 6


async def test_daily_pipeline_resume_skips_completed_steps(env: Any) -> None:
    """K5：父 JSON 中已成功步骤跳过，只执行未完成步骤。"""
    session, _factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    payload = {
        "business_date": day.isoformat(),
        "trigger": "cli",
        "steps": [
            {
                "name": "refresh_products",
                "status": "success",
                "duration_ms": 1,
                "task_run_ids": [1],
            }
        ],
    }
    parent.error_message = __import__("json").dumps(payload)
    await session.commit()
    called: list[str] = []

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        called.append(name)
        return {"status": "success", "task_run_ids": [], "detail": None}

    original = daily_pipeline._run_step
    daily_pipeline._run_step = _fake_step  # type: ignore[assignment]
    try:
        summary = await execute_daily_pipeline(
            session,
            int(parent.id),
            context=object(),  # type: ignore[arg-type]
        )
    finally:
        daily_pipeline._run_step = original  # type: ignore[assignment]
    assert "refresh_products" not in called
    assert called == [
        "collect_reviews",
        "collect_suggest",
        "normalize_and_dedup",
        "embed_pending",
        "classify_themes",
        "cluster_and_metrics",
        "write_daily_log",
    ]
    assert summary.status == "success"


async def test_scheduler_creates_once_per_business_day(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GWT-4：03:00 前不触发；到点创建一次；重启/重复 tick 不重复。"""
    from app import scheduler as scheduler_module

    session, factory = env
    monkeypatch.setattr(scheduler_module, "get_session_factory", lambda: factory)
    tz = ZoneInfo(get_settings().tz)
    today = datetime.now(tz).date()
    before = datetime.combine(today, datetime.min.time(), tzinfo=tz).replace(hour=2, minute=59)
    assert await scheduler_module.ensure_due_daily_job(before) is None
    due = before.replace(hour=3, minute=0)
    first = await scheduler_module.ensure_due_daily_job(due)
    second = await scheduler_module.ensure_due_daily_job(due.replace(minute=1))
    assert first is not None
    assert second is None
    run = await session.get(TaskRun, first)
    assert run is not None
    assert run.task_name == "daily_collect" and run.status == "running"


class _LookupHttp:
    """只返回 lookup 结果的假客户端，用于产品刷新字段保留测试。"""

    def __init__(self, track_id: int, fields: dict[str, Any] | None = None) -> None:
        self.track_id = track_id
        self.fields = fields or {}
        self.requests = 0

    async def get(self, url: str, headers: dict[str, str] | None = None) -> _FakeResponse:
        self.requests += 1
        item: dict[str, Any] = {
            "trackId": self.track_id,
            "trackName": "每日测试产品",
            **self.fields,
        }
        return _FakeResponse({"results": [item]})


class _FailSuggestSource(_FakeSuggestSource):
    """始终失败的联想源，用于熔断测试。"""

    def __init__(self) -> None:
        self.calls = 0

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        self.calls += 1
        raise FetchError("suggest unavailable")


async def test_manual_subset_stays_running_until_full(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--steps 子集执行后父任务保持 running，可继续补跑剩余步骤。"""
    session, _factory = env
    day = _business_date()
    called: list[str] = []

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        called.append(name)
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    subset = await run_daily_manual(
        session,
        day,
        context=object(),
        only_steps=["refresh_products"],  # type: ignore[arg-type]
    )
    assert subset.status == "running"
    assert subset.incomplete is True
    parent = await session.get(TaskRun, subset.parent_id)
    assert parent is not None
    await session.refresh(parent)
    assert parent.status == "running"
    assert parent.finished_at is None
    assert json.loads(parent.error_message or "{}").get("claimed_at") is None

    full = await run_daily_manual(session, day, context=object())  # type: ignore[arg-type]
    assert full.status == "success"
    assert full.incomplete is False
    assert called == [*daily_pipeline.get_daily_config().steps]
    await session.refresh(parent)
    assert parent.status == "success"
    assert parent.finished_at is not None


async def test_manual_skips_when_worker_holds_lease(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """worker 已持有租约时，CLI 不重复执行同一天的流水线。"""
    session, _factory = env
    day = _business_date()
    parent, created = await ensure_daily_job(session, day, source="scheduler", trigger="scheduler")
    assert created is True
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None
    assert claim.parent_id == int(parent.id)

    async def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("不应执行被租约持有的父任务")

    monkeypatch.setattr(daily_pipeline, "_run_step", _boom)
    summary = await run_daily_manual(session, day, context=object())  # type: ignore[arg-type]
    assert summary.skipped is True
    assert summary.status == "running"


async def test_step_timeout_marks_child_run_failed(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """步骤超时后，遗留的 running 子任务要标 failed，避免监控永久 running。"""
    session, _factory = env
    day = _business_date()

    async def _slow_step(session_, name, business_date, context, config):  # noqa: ANN001
        token = daily_pipeline._BATCH_TOKEN.get()
        child = TaskRun(
            task_name="refresh_products", source="test", trace_id=token, status="running"
        )
        other = TaskRun(
            task_name="refresh_products", source="test", trace_id="other-batch", status="running"
        )
        session_.add_all([child, other])
        await session_.flush()
        await session_.commit()
        await asyncio.sleep(30)
        return {"status": "success", "task_run_ids": [int(child.id)], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _slow_step)
    cfg = daily_pipeline.get_daily_config().model_copy(update={"step_timeout_seconds": 1})
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    summary = await execute_daily_pipeline(
        session,
        int(parent.id),
        context=object(),  # type: ignore[arg-type]
        config=cfg,
        only_steps=["refresh_products"],
    )
    assert summary.status == "failed"
    assert summary.steps[0]["error"] == "step_timeout"
    runs = (
        (await session.execute(select(TaskRun).where(TaskRun.task_name == "refresh_products")))
        .scalars()
        .all()
    )
    by_trace = {run.trace_id: run for run in runs}
    failed_runs = [run for run in runs if run.status == "failed"]
    assert len(failed_runs) == 1
    assert failed_runs[0].trace_id != "other-batch"
    assert "step_timeout" in (failed_runs[0].error_message or "")
    assert by_trace["other-batch"].status == "running"


async def test_worker_failure_preserves_steps(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """worker 执行异常时保留父 JSON 中已完成步骤，只补 fatal_error。"""
    from app import worker as worker_module

    session, factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    payload = {
        "business_date": day.isoformat(),
        "trigger": "cli",
        "steps": [{"name": "collect_reviews", "status": "success", "task_run_ids": []}],
    }
    parent.error_message = json.dumps(payload)
    await session.commit()
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None

    async def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("worker exploded")

    monkeypatch.setattr(worker_module, "get_session_factory", lambda: factory)
    monkeypatch.setattr(worker_module, "execute_daily_pipeline", _boom)
    await worker_module.execute_claimed_job(claim)

    await session.refresh(parent)
    assert parent.status == "failed"
    saved = json.loads(parent.error_message or "{}")
    assert saved["steps"] == payload["steps"]
    assert "worker exploded" in saved["fatal_error"]


async def test_suggest_service_success_and_idempotent(env: Any) -> None:
    """同一批联想词重复采集不重复入库，任务记 success。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991003, day=day)
    source = _FakeSuggestSource()
    first = await suggest_service.collect_suggest_terms(
        session, source, client=object(), fetched_date=day, request_interval_seconds=0.0
    )
    second = await suggest_service.collect_suggest_terms(
        session, source, client=object(), fetched_date=day, request_interval_seconds=0.0
    )
    assert first.status == "success"
    assert first.terms_added == 6
    assert second.terms_added == 0
    assert second.status == "success"
    assert second.empty_response is False
    assert second.terms_received == 6
    count = (await session.execute(select(func.count(SuggestTerm.id)))).scalar_one()
    assert count == 6


async def test_suggest_service_circuit_breaker(env: Any) -> None:
    """连续失败达到阈值即熔断，剩余种子不再请求，任务记 degraded。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991004, day=day)
    source = _FailSuggestSource()
    summary = await suggest_service.collect_suggest_terms(
        session,
        source,
        client=object(),
        fetched_date=day,
        request_interval_seconds=0.0,
        max_consecutive_failures=2,
    )
    assert summary.status == "degraded"
    assert summary.circuit_open is True
    assert summary.seeds_failed == 2
    assert source.calls == 2


async def test_product_refresh_preserves_missing_fields(env: Any) -> None:
    """lookup 只返回不可刷新字段时保留旧评分，并如实记 degraded/empty。"""
    session, _factory = env
    day = _business_date()
    _cat, product_id, _theme = await _seed(session, track_id=991005, day=day)
    product = await session.get(Product, product_id)
    assert product is not None
    product.avg_rating = 4.2
    product.rating_count = 321
    await session.commit()

    client = _LookupHttp(991005)
    summary = await product_refresh_service.refresh_products(session, client=client, batch_size=50)
    assert summary.status == "degraded"
    assert summary.products_updated == 0
    assert summary.products_empty == 1
    await session.refresh(product)
    assert float(product.avg_rating or 0) == 4.2
    assert product.rating_count == 321
    assert product.last_checked_at is None
    run = await session.get(TaskRun, summary.task_run_id)
    assert run is not None
    assert run.added_count == 0


async def test_product_refresh_updates_changed_fields(env: Any) -> None:
    """lookup 有可用字段且确实变化时计 updated。"""
    session, _factory = env
    day = _business_date()
    _cat, product_id, _theme = await _seed(session, track_id=991006, day=day)
    product = await session.get(Product, product_id)
    assert product is not None
    product.avg_rating = 4.2
    product.rating_count = 321
    await session.commit()

    client = _LookupHttp(991006, {"averageUserRating": 4.8, "userRatingCount": 999})
    summary = await product_refresh_service.refresh_products(session, client=client, batch_size=50)
    assert summary.status == "success"
    assert summary.products_updated == 1
    await session.refresh(product)
    assert float(product.avg_rating or 0) == 4.8
    assert product.rating_count == 999
    assert product.last_checked_at is not None


async def test_scheduler_ignores_other_business_dates(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """昨天的 CLI 父任务不阻塞今天 03:00 的调度；今天的父任务存在则不再创建。"""
    from app import scheduler as scheduler_module

    session, factory = env
    monkeypatch.setattr(scheduler_module, "get_session_factory", lambda: factory)
    tz = ZoneInfo(get_settings().tz)
    today = datetime.now(tz).date()
    yesterday = today - timedelta(days=1)
    old, _ = await ensure_daily_job(session, yesterday, source="cli", trigger="cli")
    assert old is not None
    due = datetime.combine(today, datetime.min.time(), tzinfo=tz).replace(hour=3)
    created = await scheduler_module.ensure_due_daily_job(due)
    assert created is not None
    assert await scheduler_module.ensure_due_daily_job(due) is None


async def test_manual_rerun_clears_fatal_error(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """worker 兜底失败后人工重跑：成功后父 JSON 不再保留旧 fatal_error。"""
    session, _factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    await fail_daily_job(session, int(parent.id), "worker_error: boom")

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    summary = await run_daily_manual(session, day, context=object())  # type: ignore[arg-type]
    assert summary.status == "success"
    await session.refresh(parent)
    payload = json.loads(parent.error_message or "{}")
    assert "fatal_error" not in payload


async def test_ensure_daily_job_concurrent_creates_one(env: Any) -> None:
    """两个会话并发 ensure 同一业务日：advisory lock 下只创建一条父任务。"""
    session, factory = env
    day = _business_date()

    async def _ensure() -> tuple[int, bool]:
        async with factory() as other:
            run, created = await ensure_daily_job(other, day, source="cli", trigger="cli")
            return int(run.id), created

    (first_id, first_created), (second_id, second_created) = await asyncio.gather(
        _ensure(), _ensure()
    )
    assert first_id == second_id
    assert sorted([first_created, second_created]) == [False, True]
    runs = (
        await session.execute(
            select(func.count(TaskRun.id)).where(TaskRun.task_name == "daily_collect")
        )
    ).scalar_one()
    assert runs == 1


async def test_claim_lease_expires_and_allows_new_owner(env: Any) -> None:
    """租约过期后另一个执行器可以重新领取，owner token 不同。"""
    session, _factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    first = await claim_daily_job(session, owner="worker", lease_seconds=60)
    assert first is not None
    payload = json.loads(parent.error_message or "{}")
    payload["claimed_at"] = (datetime.now(UTC) - timedelta(seconds=120)).isoformat()
    parent.error_message = json.dumps(payload)
    await session.commit()
    second = await claim_daily_job(session, owner="cli", lease_seconds=60)
    assert second is not None
    assert second.parent_id == first.parent_id
    assert second.owner != first.owner


async def test_execute_rejects_stale_claim(env: Any) -> None:
    """父 JSON 的 claim_owner 已被替换时，旧执行器不得继续写入。"""
    session, _factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None
    payload = json.loads(parent.error_message or "{}")
    payload["claim_owner"] = "other:token"
    parent.error_message = json.dumps(payload)
    await session.commit()
    with pytest.raises(ValueError, match="claim"):
        await execute_daily_pipeline(
            session,
            int(parent.id),
            context=object(),
            claim=claim,  # type: ignore[arg-type]
        )


async def test_partial_step_continues_and_parent_partial(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """某一步 degraded 后继续执行后续步骤，父任务最终 partial。"""
    session, _factory = env
    day = _business_date()
    called: list[str] = []

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        called.append(name)
        status = "degraded" if name == "collect_suggest" else "success"
        return {"status": status, "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    summary = await execute_daily_pipeline(session, int(parent.id), context=object())  # type: ignore[arg-type]
    assert called == list(daily_pipeline.get_daily_config().steps)
    assert summary.status == "partial"
    await session.refresh(parent)
    assert parent.status == "partial"


async def test_runtime_exceeded_stops_before_step(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """父任务总时长预算耗尽后不再启动下一步，记 daily_runtime_exceeded。"""
    session, _factory = env
    day = _business_date()
    real_datetime = daily_pipeline.datetime
    calls = {"n": 0}

    class _FakeDateTime(real_datetime):  # type: ignore[misc, valid-type]
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            calls["n"] += 1
            base = real_datetime.now(tz)
            return base + timedelta(minutes=5) if calls["n"] > 1 else base

    monkeypatch.setattr(daily_pipeline, "datetime", _FakeDateTime)
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    cfg = daily_pipeline.get_daily_config().model_copy(update={"max_daily_runtime_minutes": 1})
    summary = await execute_daily_pipeline(
        session,
        int(parent.id),
        context=object(),  # type: ignore[arg-type]
        config=cfg,
        only_steps=["refresh_products"],
    )
    assert summary.status == "failed"
    assert summary.steps[0]["error"] == "daily_runtime_exceeded"


async def test_worker_execute_claim_success(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """worker 领取凭据后执行完整八步（fake step）并写成功状态。"""
    from app import worker as worker_module

    session, factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="scheduler", trigger="scheduler")
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    monkeypatch.setattr(worker_module, "get_session_factory", lambda: factory)
    await worker_module.execute_claimed_job(claim)
    await session.refresh(parent)
    assert parent.status == "success"


async def test_product_refresh_batch_failure_degrades(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """lookup 整批失败时，产品刷新记 degraded 且失败数覆盖全部产品。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991007, day=day)

    async def _fail(*args: Any, **kwargs: Any) -> Any:
        raise FetchError("lookup unavailable")

    monkeypatch.setattr(product_refresh_service, "lookup_products", _fail)
    summary = await product_refresh_service.refresh_products(
        session, client=_LookupHttp(991007), batch_size=50
    )
    assert summary.status == "degraded"
    assert summary.products_updated == 0
    assert summary.products_failed == 1


async def test_update_log_counts_suggest_terms(env: Any) -> None:
    """更新日志按 fetched_date 统计 suggest_term，不再恒为 0。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991008, day=day)
    session.add_all(
        [
            SuggestTerm(
                source="suggest_baidu",
                term=f"联想词-{i}",
                seed="每日品类",
                fetched_date=day,
                position=i,
            )
            for i in range(1, 4)
        ]
    )
    await session.commit()
    item = await update_log_service.write_daily_update_log(session, day, invalidate=False)
    assert item.source_added["suggest_baidu"] == 3


async def test_manual_rerun_after_failure_with_active_lease(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """worker 失败释放租约后，CLI 可立即重跑（不必等租约过期）。"""
    session, _factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="scheduler", trigger="scheduler")
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None
    await fail_daily_job(session, int(parent.id), "worker_error: boom", owner=claim.owner)

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    summary = await run_daily_manual(session, day, context=object())  # type: ignore[arg-type]
    assert summary.skipped is False
    assert summary.status == "success"
    await session.refresh(parent)
    assert parent.status == "success"


async def test_concurrent_manual_rerun_only_one_executes(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个 CLI 并发重跑同一 failed 父任务：CAS 只让一个执行。"""
    session, factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="scheduler", trigger="scheduler")
    await fail_daily_job(session, int(parent.id), "worker_error: boom")
    calls: list[str] = []

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        calls.append(name)
        await asyncio.sleep(0.05)
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)

    async def _run() -> DailyRunSummary:
        async with factory() as other:
            return await run_daily_manual(other, day, context=object())  # type: ignore[arg-type]

    results = await asyncio.gather(_run(), _run())
    assert sum(1 for result in results if not result.skipped) == 1
    assert all(result.status != "failed" for result in results if result.skipped)
    assert len(calls) == len(daily_pipeline.get_daily_config().steps)


async def test_fencing_stops_stale_executor_after_takeover(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """执行中租约过期被 B 接管后，A 的下一次保存必须失败且不覆盖 B。"""
    session, factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="scheduler", trigger="scheduler")
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None
    takeover: dict[str, Any] = {}

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        async with factory() as other:
            run = await other.get(TaskRun, int(parent.id))
            assert run is not None
            payload = json.loads(run.error_message or "{}")
            payload["claimed_at"] = (datetime.now(UTC) - timedelta(hours=7)).isoformat()
            run.error_message = json.dumps(payload)
            await other.commit()
            fresh = await claim_daily_job(other, owner="cli")
            assert fresh is not None
            takeover["claim"] = fresh
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    summary = await execute_daily_pipeline(
        session,
        int(parent.id),
        context=object(),  # type: ignore[arg-type]
        claim=claim,
    )
    assert summary.lease_lost is True
    await session.refresh(parent)
    assert parent.status == "running"
    payload = json.loads(parent.error_message or "{}")
    assert payload["claim_owner"] == takeover["claim"].owner


async def test_fail_daily_job_respects_claim_owner(env: Any) -> None:
    """失败兜底只能由当前 claim owner 写入，旧执行器不能覆盖新租约。"""
    session, _factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="scheduler", trigger="scheduler")
    claim = await claim_daily_job(session, owner="worker")
    assert claim is not None
    await fail_daily_job(session, int(parent.id), "wrong owner", owner="other:token")
    await session.refresh(parent)
    assert parent.status == "running"
    await fail_daily_job(session, int(parent.id), "boom", owner=claim.owner)
    await session.refresh(parent)
    assert parent.status == "failed"


async def test_claim_refreshes_stale_identity_map(env: Any) -> None:
    """A 会话先 ensure 后，B 已 claim；A 再 claim 必须看到新 owner 并跳过。"""
    session, factory = env
    day = _business_date()
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    async with factory() as worker:
        worker_claim = await claim_daily_job(worker, owner="worker")
        assert worker_claim is not None

    # session 的 identity map 里仍是 ensure 时的无 claim 对象。
    cli_claim = await claim_daily_job(session, owner="cli")
    assert cli_claim is None
    await session.refresh(parent)
    payload = json.loads(parent.error_message or "{}")
    assert payload["claim_owner"] == worker_claim.owner


async def test_context_token_isolated_between_parents(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个父任务并发执行时各自持有独立 batch token。"""
    session, factory = env
    day = _business_date()
    tokens: list[str | None] = []

    async def _fake_step(session_, name, business_date, context, config):  # noqa: ANN001
        tokens.append(daily_pipeline._BATCH_TOKEN.get())
        await asyncio.sleep(0)
        return {"status": "success", "task_run_ids": [], "detail": None}

    monkeypatch.setattr(daily_pipeline, "_run_step", _fake_step)
    first, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    second, _ = await ensure_daily_job(
        session, day - timedelta(days=1), source="cli", trigger="cli"
    )
    first_id, second_id = int(first.id), int(second.id)

    async def _run(parent_id: int) -> DailyRunSummary:
        async with factory() as other:
            return await execute_daily_pipeline(
                other,
                parent_id,
                context=object(),  # type: ignore[arg-type]
                only_steps=["refresh_products"],
            )

    await asyncio.gather(_run(first_id), _run(second_id))
    assert len(tokens) == 2
    assert tokens[0] is not None and tokens[1] is not None
    assert tokens[0] != tokens[1]
    assert daily_pipeline._BATCH_TOKEN.get() is None


async def test_daily_pipeline_isolates_broken_watch_subtask(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DR-049：监控子任务异常时主步骤仍 success，后续步骤继续，watch TaskRun failed。"""
    session, _factory = env
    day = _business_date()
    await _seed(session, track_id=991301, day=day)
    product = (await session.execute(select(Product))).scalars().one()
    user = AppUser(
        email="daily-watch-broken@example.com", password_hash="x", role="user", is_active=True
    )
    session.add(user)
    await session.flush()
    session.add(
        WatchKeyword(
            user_id=int(user.id),
            keyword="记账",
            normalized_keyword="记账",
            status="active",
        )
    )
    await session.commit()
    context = _context(991301, day, product)
    context.watch_sources = [_BrokenWatchSource()]

    async def _fake_invalidate(*, reason: str, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(update_log_service, "invalidate_public_caches", _fake_invalidate)
    parent, _ = await ensure_daily_job(session, day, source="cli", trigger="cli")
    summary = await execute_daily_pipeline(session, int(parent.id), context=context)

    assert summary.status == "success"
    assert len(summary.steps) == 8
    suggest_step = next(step for step in summary.steps if step["name"] == "collect_suggest")
    assert suggest_step["status"] == "success"
    assert suggest_step["detail"]["watch"]["status"] == "failed"
    watch_run = (
        await session.execute(select(TaskRun).where(TaskRun.task_name == "collect_watch_keywords"))
    ).scalar_one()
    assert watch_run.status == "failed"
