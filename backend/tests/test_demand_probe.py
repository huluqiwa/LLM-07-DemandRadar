"""DR-048 需求探针：四源采集、跨源聚合、失败降级与公开 API 真库测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.collector.base import FetchError
from app.demand_probe_config import get_demand_probe_config
from app.main import app
from app.models.catalog import DemandProbe, SuggestTerm
from app.models.tasks import TaskRun
from app.models.theme import Cluster
from app.schemas.demand_probe import DemandProbeListResponse
from app.services import demand_probe as service


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE demand_probe, suggest_term, task_run, task_state, "
                    "evidence, product, category, theme, cluster_version, cluster_evidence, "
                    "cluster, theme_candidate, raw_review, snapshot, app_user "
                    "RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def env(migrated_db: str):
    """干净测试库 + 会话工厂；用例结束再次清空。"""
    await _truncate(migrated_db)
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session, factory
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


def _config(**updates: Any) -> Any:
    cfg = get_demand_probe_config()
    return cfg.model_copy(update={"request_interval_seconds": 0.0, **updates})


class FakeSource:
    """可控公开联想源：按种子返回固定词条，可整体失败。"""

    def __init__(self, key: str, label: str, *, terms: list[str], fail: bool = False) -> None:
        self.key = key
        self.label = label
        self.terms = terms
        self.fail = fail
        self.calls: list[str] = []

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        self.calls.append(seed)
        if self.fail:
            raise FetchError(f"{self.key} down")
        return [f"{seed}{term}" for term in self.terms]


def _sources() -> list[FakeSource]:
    return [
        FakeSource("baidu", "百度", terms=["记录单词", "记录每天支出", "赚钱", "记账"]),
        FakeSource("360", "360", terms=["记录每天支出", "记录单词"]),
        FakeSource("sogou", "搜狗", terms=["记录单词", "记录每天支出"]),
        FakeSource("bilibili", "B站", terms=["记录单词"]),
    ]


async def _count(session: AsyncSession, model: Any) -> int:
    return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


async def test_collect_three_templates_four_sources_and_aggregate(env: Any) -> None:
    """GWT-1/2：3 模板 × 4 源原始落库，去模板后跨源合并为需求句。"""
    session, _ = env
    cfg = _config()
    sources = _sources()
    today = service.business_today()

    summary = await service.collect_demand_probe(
        session, sources, client=object(), fetched_date=today, config=cfg
    )

    assert summary.status == "success"
    assert summary.sources_total == 4
    assert summary.raw_added == 27
    assert summary.probes_upserted == 2
    assert await _count(session, SuggestTerm) == 27
    assert await _count(session, DemandProbe) == 2
    assert all(len(source.calls) == 3 for source in sources)

    rows = (await session.execute(select(DemandProbe).order_by(DemandProbe.term))).scalars().all()
    by_term = {row.term: row for row in rows}
    assert set(by_term) == {"记录单词", "记录每天支出"}
    word = by_term["记录单词"]
    assert word.source_count == 4
    assert word.best_rank == 1
    assert word.days_seen == 1
    assert word.first_seen == today and word.last_seen == today
    assert word.sources == {"baidu": 1, "360": 2, "sogou": 1, "bilibili": 1}
    assert len(word.raw_examples) == 5
    assert all("赚钱" not in str(example) for example in word.raw_examples)

    run = (
        await session.execute(select(TaskRun).where(TaskRun.id == summary.task_run_id))
    ).scalar_one()
    assert run.task_name == "collect_demand_probe"
    assert run.source == "demand_probe"
    assert run.status == "success"
    assert run.added_count == 27
    assert run.finished_at is not None


async def test_multiple_days_merge_first_last_and_days_seen(env: Any) -> None:
    """GWT-2：同一句连续出现多日，days_seen/first_seen/last_seen 累加。"""
    session, _ = env
    cfg = _config()
    today = service.business_today()
    yesterday = today - timedelta(days=1)

    await service.collect_demand_probe(
        session, _sources(), client=object(), fetched_date=yesterday, config=cfg
    )
    await service.collect_demand_probe(
        session, _sources(), client=object(), fetched_date=today, config=cfg
    )

    row = (
        await session.execute(select(DemandProbe).where(DemandProbe.term == "记录单词"))
    ).scalar_one()
    assert row.days_seen == 2
    assert row.first_seen == yesterday
    assert row.last_seen == today
    assert row.source_count == 4


async def test_first_seen_survives_absence_longer_than_window(env: Any) -> None:
    """GWT-3：停更超过窗口后再次出现，first_seen 不被窗口最小值覆盖。"""
    session, _ = env
    cfg = _config()
    today = service.business_today()
    first_day = today - timedelta(days=cfg.window_days + 10)

    await service.collect_demand_probe(
        session, _sources(), client=object(), fetched_date=first_day, config=cfg
    )
    await service.collect_demand_probe(
        session, _sources(), client=object(), fetched_date=today, config=cfg
    )

    row = (
        await session.execute(select(DemandProbe).where(DemandProbe.term == "记录单词"))
    ).scalar_one()
    assert row.first_seen == first_day
    assert row.last_seen == today
    assert row.days_seen == 1  # 窗口内只出现 today 一天


async def test_one_source_failure_is_partial_and_does_not_block(env: Any) -> None:
    """GWT-5：单源超时只记 partial，其他来源照常入库。"""
    session, _ = env
    cfg = _config()
    sources = _sources()
    sources[0].fail = True
    summary = await service.collect_demand_probe(
        session, sources, client=object(), fetched_date=service.business_today(), config=cfg
    )

    assert summary.status == "partial"
    assert summary.sources_failed == 1
    assert summary.raw_added == 15
    assert await _count(session, DemandProbe) == 2
    row = (
        await session.execute(select(DemandProbe).where(DemandProbe.term == "记录单词"))
    ).scalar_one()
    assert "baidu" not in row.sources
    assert row.source_count == 3


async def test_all_sources_failure_is_degraded(env: Any) -> None:
    """GWT-5：四源全挂才 degraded，任务留痕且不抛裸错到前台。"""
    session, _ = env
    sources = _sources()
    for source in sources:
        source.fail = True
    summary = await service.collect_demand_probe(
        session,
        sources,
        client=object(),
        fetched_date=service.business_today(),
        config=_config(),
    )

    assert summary.status == "degraded"
    assert summary.sources_failed == 4
    assert summary.raw_added == 0
    assert summary.probes_upserted == 0
    assert await _count(session, DemandProbe) == 0
    run = (
        await session.execute(select(TaskRun).where(TaskRun.id == summary.task_run_id))
    ).scalar_one()
    assert run.status == "degraded"


async def test_unexpected_source_error_marks_task_failed(env: Any) -> None:
    """意外异常（非 FetchError）也要先 rollback 再留 failed 痕迹，不能永久 running。"""
    session, _ = env

    class ExplodingSource:
        key = "boom"
        label = "boom"

        async def fetch_seed(self, client: Any, seed: str) -> list[str]:
            raise RuntimeError("unexpected boom")

    with pytest.raises(RuntimeError):
        await service.collect_demand_probe(
            session,
            [ExplodingSource()],
            client=object(),
            fetched_date=service.business_today(),
            config=_config(),
            trace_id="trace-dr048",
        )
    run = (
        await session.execute(
            select(TaskRun)
            .where(TaskRun.task_name == "collect_demand_probe")
            .order_by(TaskRun.id.desc())
            .limit(1)
        )
    ).scalar_one()
    assert run.status == "failed"
    assert run.trace_id == "trace-dr048"
    assert "RuntimeError" in (run.error_message or "")
    assert run.finished_at is not None


async def test_db_error_after_run_creation_rolls_back_and_marks_failed(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DB 操作已让事务失效时，异常分支仍能把 run 标 failed（不抛 PendingRollbackError）。"""
    session, _ = env

    async def _boom(session_: AsyncSession, config: Any, *, today: Any) -> int:
        await session_.execute(text("SELECT 1 / 0"))
        return 0

    monkeypatch.setattr(service, "refresh_demand_probes", _boom)
    with pytest.raises(DBAPIError):
        await service.collect_demand_probe(
            session,
            _sources(),
            client=object(),
            fetched_date=service.business_today(),
            config=_config(),
            trace_id="trace-db-boom",
        )
    run = (
        await session.execute(
            select(TaskRun)
            .where(TaskRun.task_name == "collect_demand_probe")
            .order_by(TaskRun.id.desc())
            .limit(1)
        )
    ).scalar_one()
    assert run.status == "failed"
    assert run.trace_id == "trace-db-boom"
    assert run.finished_at is not None


async def test_public_api_sorted_labels_limit_and_empty(env: Any) -> None:
    """GWT-3/4：公开 API 只读、按跨源覆盖排序、来源带中文标签，空库不 500。"""
    session, _ = env
    today = service.business_today()

    async def _override_session():
        yield session

    app.dependency_overrides[app_db.get_session] = _override_session
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            empty = await client.get("/api/demand-probes")
            assert empty.status_code == 200
            assert DemandProbeListResponse.model_validate(empty.json()).items == []

            # 业务日 00:00 前 5 小时的 UTC 时间：按 Asia/Shanghai 应显示为 today。
            boundary = datetime(today.year, today.month, today.day, tzinfo=UTC) - timedelta(hours=5)
            session.add_all(
                [
                    DemandProbe(
                        term="记录单词",
                        normalized_term="记录单词",
                        raw_examples=[
                            {
                                "source": "baidu",
                                "seed": "有没有一个App可以",
                                "term": "有没有一个app可以记录单词",
                                "position": 1,
                                "fetched_date": today.isoformat(),
                            }
                        ],
                        sources={"baidu": 1, "360": 2, "sogou": 1, "bilibili": 1},
                        source_count=4,
                        best_rank=1,
                        days_seen=3,
                        first_seen=today - timedelta(days=2),
                        last_seen=today,
                        updated_at=boundary,
                    ),
                    Cluster(
                        title="记录单词",
                        one_liner="用户找不到能记录单词的轻量工具",
                        status="published",
                        evidence_count=7,
                    ),
                    Cluster(
                        title="完全无关的另一类抱怨",
                        one_liner="外卖配送太慢",
                        status="published",
                        evidence_count=99,
                    ),
                    DemandProbe(
                        term="提醒生活支出",
                        normalized_term="提醒生活支出",
                        raw_examples=[],
                        sources={"baidu": 5, "360": 2},
                        source_count=2,
                        best_rank=2,
                        days_seen=1,
                        first_seen=today,
                        last_seen=today,
                        updated_at=boundary,
                    ),
                ]
            )
            await session.commit()

            response = await client.get("/api/demand-probes?limit=1")
            assert response.status_code == 200
            assert response.headers["cache-control"] == "public, max-age=300"
            payload = DemandProbeListResponse.model_validate(response.json())
            assert payload.total == 2
            assert payload.window_days == get_demand_probe_config().window_days
            assert payload.data_updated_at == service.business_today()
            item = payload.items[0]
            assert item.term == "记录单词"
            assert item.source_count == 4
            assert item.days_seen == 3
            assert item.related_evidence_count == 7
            full = await client.get("/api/demand-probes?limit=2")
            full_payload = DemandProbeListResponse.model_validate(full.json())
            second = next(entry for entry in full_payload.items if entry.term == "提醒生活支出")
            assert second.related_evidence_count == 0
            assert len(item.raw_examples) == 1
            assert item.raw_examples[0].source == "baidu"
            assert item.raw_examples[0].term == "有没有一个app可以记录单词"
            assert [(src.source, src.label, src.best_rank) for src in item.sources] == [
                ("baidu", "百度", 1),
                ("sogou", "搜狗", 1),
                ("bilibili", "B站", 1),
                ("360", "360", 2),
            ]
    finally:
        app.dependency_overrides.clear()


async def test_window_excludes_stale_probes(env: Any) -> None:
    """GWT-3：窗口外的旧需求句不出现在 Top 列表。"""
    session, _ = env
    cfg = _config()
    today = service.business_today()
    stale = today - timedelta(days=cfg.window_days + 5)
    session.add(
        DemandProbe(
            term="过期的需求句",
            normalized_term="过期的需求句",
            raw_examples=[],
            sources={"baidu": 1},
            source_count=1,
            best_rank=1,
            days_seen=1,
            first_seen=stale,
            last_seen=stale,
        )
    )
    await session.commit()
    rows, _ = await service.list_demand_probes(session, limit=20, window_days=cfg.window_days)
    assert rows == []
