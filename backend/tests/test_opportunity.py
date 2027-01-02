"""DR-052 机会简报公开接口的真库集成与业务场景测试。"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.api_config import get_api_config
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.metrics import Snapshot
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.opportunity_config import get_opportunity_config
from app.routers import opportunity as opportunity_router

SECRET_BODY = "绝不应该出现在机会简报接口里的评论正文" * 6


class FakeRedis:
    """内存版 Redis，记录 setex 的 TTL 便于断言缓存行为。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        return True


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, product, category, theme, task_state, task_run, "
                    "snapshot, app_user RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def session(migrated_db: str):
    """每个用例一个干净测试库 + 独立会话。"""
    await _truncate(migrated_db)
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            yield s
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


@pytest.fixture
async def api(session: AsyncSession):
    """挂载测试会话与 fake Redis 的 HTTP 客户端。"""
    fake = FakeRedis()

    async def _override_session():
        yield session

    app.dependency_overrides[app_db.get_session] = _override_session
    app.dependency_overrides[opportunity_router.get_cache_client] = lambda: fake
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, fake
    finally:
        app.dependency_overrides.clear()


async def _seed(
    session: AsyncSession,
    *,
    status: str = "published",
    counter_evidence: str | None = None,
    gap_score: float = 45.0,
    include_evidence_ids: bool = True,
) -> dict[str, Any]:
    """构造 1 个已发布簇：3 个成员产品、10 条证据、1 个低缺口替代产品。"""
    category = Category(code="accounting", name="记账理财")
    theme = Theme(code="ads_wall", name="开屏与会员墙", keywords=["占位甲"], priority=90)
    session.add_all([category, theme])
    await session.flush()

    def product(
        track_id: int,
        name: str,
        *,
        coverage_end: date = date(2026, 12, 20),
        is_active: bool = True,
    ) -> Product:
        return Product(
            itunes_track_id=track_id,
            name=name,
            category_id=category.id,
            coverage_start=date(2026, 11, 1),
            coverage_end=coverage_end,
            is_active=is_active,
        )

    p1 = product(30001, "甲产品")
    p2 = product(30002, "乙产品")
    p3 = product(30003, "丙产品")
    p_ref = product(30004, "丁低缺口", coverage_end=date(2026, 12, 28))
    p_inactive = product(30005, "戊停用", coverage_end=date(2026, 12, 31), is_active=False)
    session.add_all([p1, p2, p3, p_ref, p_inactive])
    await session.flush()

    def metrics(gap: float, share: float) -> dict[str, Any]:
        return {
            "sample_sufficient": True,
            "negative_count_30d": 20,
            "themes": [
                {
                    "theme_id": theme.id,
                    "theme_code": theme.code,
                    "theme_name": theme.name,
                    "cnt_30d": 10,
                    "theme_share": share,
                    "gap_score": gap,
                    "gap_grade": "高" if gap >= 30 else "观察",
                }
            ],
        }

    session.add_all(
        [
            Snapshot(
                scope="product",
                scope_id=p1.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(55.0, 0.8),
            ),
            Snapshot(
                scope="product",
                scope_id=p2.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(45.0, 0.7),
            ),
            Snapshot(
                scope="product",
                scope_id=p3.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(35.0, 0.6),
            ),
            Snapshot(
                scope="product",
                scope_id=p_ref.id,
                snapshot_date=date(2026, 12, 20),
                metrics=metrics(10.0, 0.2),
            ),
        ]
    )
    await session.flush()

    def evidence(
        product: Product, review_date: date, rating: int, summary: str, ref: str
    ) -> Evidence:
        return Evidence(
            product_id=product.id,
            source="appstore",
            channel="appstore",
            source_ref=ref,
            source_url=f"https://example.test/review/{ref}",
            rating=rating,
            body=SECRET_BODY,
            summary_60=summary,
            review_date=review_date,
            theme_id=theme.id,
            dedup_hash=f"dr052-{ref}",
        )

    rows = [
        evidence(p1, date(2026, 12, 20), 1, "甲一摘要", "a1"),
        evidence(p1, date(2026, 12, 18), 2, "甲二摘要", "a2"),
        evidence(p1, date(2026, 12, 10), 1, "甲三摘要", "a3"),
        evidence(p1, date(2026, 12, 1), 2, "甲四摘要", "a4"),
        evidence(p2, date(2026, 12, 15), 1, "乙一摘要", "b1"),
        evidence(p2, date(2026, 12, 9), 2, "乙二摘要", "b2"),
        evidence(p2, date(2026, 11, 20), 1, "乙三摘要", "b3"),
        evidence(p3, date(2026, 12, 12), 2, "丙一摘要", "c1"),
        evidence(p3, date(2026, 12, 5), 1, "丙二摘要", "c2"),
        evidence(p3, date(2026, 11, 1), 2, "丙三摘要", "c3"),
    ]
    session.add_all(rows)
    await session.flush()

    cluster = Cluster(
        title="快照标题",
        one_liner="快照定义",
        category_id=category.id,
        theme_id=theme.id,
        scene_tags=["通勤途中"],
        audience_tags=["高频记账用户"],
        counter_evidence=counter_evidence,
        status=status,
        version=1,
        gap_score=gap_score,
        signal_level="A",
        trend="up",
        evidence_count=10,
        product_count=3,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 20),
    )
    session.add(cluster)
    await session.flush()
    session.add_all([ClusterEvidence(cluster_id=cluster.id, evidence_id=row.id) for row in rows])
    snapshot: dict[str, Any] = {
        "id": cluster.id,
        "title": cluster.title,
        "one_liner": cluster.one_liner,
        "trend": "up",
        "status": status,
        "version": 1,
        "theme_id": theme.id,
        "gap_score": f"{gap_score:.2f}",
        "category_id": category.id,
        "coverage_start": "2026-11-01",
        "coverage_end": "2026-12-20",
        "published_at": "2026-12-21T03:00:00+08:00",
        "published_by": 1,
        "signal_level": "A",
        "audience_tags": ["高频记账用户"],
        "scene_tags": ["通勤途中"],
        "counter_evidence": counter_evidence,
        "product_count": 3,
        "evidence_count": 10,
    }
    if include_evidence_ids:
        snapshot["evidence_ids"] = [row.id for row in rows]
    session.add(ClusterVersion(cluster_id=cluster.id, version=1, snapshot=snapshot))
    await session.flush()
    return {
        "cluster": cluster,
        "snapshot": snapshot,
        "products": [p1, p2, p3, p_ref, p_inactive],
    }


@pytest.mark.asyncio
async def test_opportunity_brief_returns_verdict_sections_and_caches(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-1/2/3/4/5/7/9：首屏判断、证据、标签、竞品缺口与缓存。"""
    seeded = await _seed(session)
    await session.commit()
    cluster_id = seeded["cluster"].id
    client, fake = api

    resp = await client.get(f"/api/opportunities/{cluster_id}")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "public, max-age=300"
    body = resp.json()
    assert body["cluster_id"] == cluster_id
    assert body["version"] == 1
    assert body["data_cutoff"] == "2026-12-20"
    assert body["verdict"]["code"] == "priority_validate"
    assert body["verdict"]["label"] == "优先验证"
    assert body["verdict"]["confidence"] == "medium"
    assert len(body["verdict"]["reasons"]) == 3
    assert body["verdict"]["data_gaps"] == []
    assert body["summary"]["title"] == "快照标题"
    assert body["summary"]["gap_score"] == 45.0
    assert body["summary"]["product_count"] == 3
    assert body["audience"]["audience_tags"] == ["高频记账用户"]
    assert body["audience"]["scene_tags"] == ["通勤途中"]
    assert body["why_now"]["recent_evidence_count"] == 3
    assert body["alternatives"]["items"][0]["name"] == "丁低缺口"
    assert len(body["competitor_gap"]["items"]) == 3
    assert body["wedge"]["items"]
    assert body["validation"]["items"]
    assert body["risks"]["items"]
    assert len(body["evidence"]) == 5
    assert all(item["summary_60"] for item in body["evidence"])
    assert body["evidence"][0]["rating"] == 1
    assert SECRET_BODY not in resp.text

    key = f"{get_api_config().cluster_cache_prefix}:brief:{cluster_id}"
    assert key in fake.store
    assert fake.ttls[key] == 300

    # 第二次请求命中缓存，内容与首次一致
    cached = await client.get(f"/api/opportunities/{cluster_id}")
    assert cached.status_code == 200
    assert cached.json()["verdict"] == body["verdict"]


@pytest.mark.asyncio
async def test_opportunity_brief_hides_draft_cluster(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-8：草稿簇不得出现在机会简报接口。"""
    seeded = await _seed(session, status="draft")
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 404
    assert "快照标题" not in resp.text


@pytest.mark.asyncio
async def test_opportunity_brief_requires_latest_snapshot(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-8：缺最新发布快照时同样 404。"""
    seeded = await _seed(session)
    await session.execute(
        text("DELETE FROM cluster_version WHERE cluster_id = :cid"),
        {"cid": seeded["cluster"].id},
    )
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 404
    assert "快照标题" not in resp.text


@pytest.mark.asyncio
async def test_opportunity_brief_hides_archived_cluster(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-8：归档簇同样不得公开。"""
    seeded = await _seed(session, status="archived")
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 404
    assert resp.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_opportunity_brief_observe_when_gap_below_threshold(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-1：缺口分不足阈值 → 持续观察，不冒充优先验证。"""
    seeded = await _seed(session, gap_score=20.0)
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"]["code"] == "observe"
    assert body["verdict"]["label"] == "持续观察"


@pytest.mark.asyncio
async def test_opportunity_brief_counter_evidence_is_risk_not_gap(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-7：反证记录展示在风险区，不反向提示“还需要补的数据”。"""
    seeded = await _seed(session, counter_evidence="有用户说没有这个问题")
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["risks"]["counter_evidence"] == "有用户说没有这个问题"
    assert "存在反证记录，需在验证阶段确认边界" in body["risks"]["items"]
    assert "存在反证记录，需在验证阶段确认边界" not in body["verdict"]["data_gaps"]


@pytest.mark.asyncio
async def test_opportunity_brief_old_snapshot_falls_back_to_live_members(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """旧快照缺 evidence_ids 时回退实时成员，不 500/不空证据。"""
    seeded = await _seed(session, include_evidence_ids=False)
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 200
    assert len(resp.json()["evidence"]) == 5


@pytest.mark.asyncio
async def test_opportunity_brief_disabled_returns_503(
    session: AsyncSession,
    api: tuple[AsyncClient, FakeRedis],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """配置关闭时返回 503，不执行数据库组装。"""
    seeded = await _seed(session)
    await session.commit()
    client, _ = api
    cfg = get_opportunity_config().model_copy(update={"enabled": False})
    monkeypatch.setattr(opportunity_router, "get_opportunity_config", lambda: cfg)

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 503
    assert resp.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_recent_window_uses_data_cutoff_not_coverage_end(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """GWT-3：“最近 7 天”以页面数据截止为锚，而不是更早的簇覆盖结束日。"""
    seeded = await _seed(session)
    product = seeded["products"][3]
    other_theme = Theme(code="other_topic", name="其他主题", keywords=["占位乙"], priority=50)
    session.add(other_theme)
    await session.flush()
    extra = Evidence(
        product_id=product.id,
        source="appstore",
        channel="appstore",
        source_ref="fresh-1",
        source_url="https://example.test/review/fresh-1",
        rating=1,
        body=SECRET_BODY,
        summary_60="更晚的一条证据",
        review_date=date(2026, 12, 25),
        theme_id=seeded["cluster"].theme_id,
        dedup_hash="dr052-fresh-1",
    )
    unrelated_theme = Evidence(
        product_id=seeded["products"][0].id,
        source="appstore",
        channel="appstore",
        source_ref="fresh-other-theme",
        source_url="https://example.test/review/fresh-other-theme",
        rating=1,
        body=SECRET_BODY,
        summary_60="其他主题的证据",
        review_date=date(2026, 12, 24),
        theme_id=other_theme.id,
        dedup_hash="dr052-fresh-other-theme",
    )
    inactive_evidence = Evidence(
        product_id=seeded["products"][4].id,
        source="appstore",
        channel="appstore",
        source_ref="fresh-inactive",
        source_url="https://example.test/review/fresh-inactive",
        rating=1,
        body=SECRET_BODY,
        summary_60="停用产品上的证据",
        review_date=date(2026, 12, 24),
        theme_id=seeded["cluster"].theme_id,
        dedup_hash="dr052-fresh-inactive",
    )
    session.add_all([extra, unrelated_theme, inactive_evidence])
    product.coverage_end = date(2026, 12, 25)
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data_cutoff"] == "2026-12-25"
    assert body["why_now"]["recent_evidence_count"] == 2
    assert body["why_now"]["recent_scope"] == "category_theme"
    assert body["why_now"]["coverage_stale"] is False
    assert body["why_now"]["coverage_short"] is False


@pytest.mark.asyncio
async def test_why_now_marks_stale_category_coverage(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """A.2.5：同品类覆盖止于窗口前时，页面必须标“样本区间不足/数据止于 X”。"""
    seeded = await _seed(session)
    seeded["products"][3].coverage_end = date(2026, 12, 20)
    other_category = Category(code="other", name="其他品类")
    session.add(other_category)
    await session.flush()
    other_product = Product(
        itunes_track_id=30099,
        name="其他品类在架产品",
        category_id=other_category.id,
        coverage_start=date(2026, 12, 1),
        coverage_end=date(2026, 12, 31),
        is_active=True,
    )
    session.add(other_product)
    await session.flush()
    session.add(
        Evidence(
            product_id=other_product.id,
            source="appstore",
            channel="appstore",
            source_ref="fresh-stale-1",
            source_url="https://example.test/review/fresh-stale-1",
            rating=1,
            body=SECRET_BODY,
            summary_60="其他品类的一条证据",
            review_date=date(2026, 12, 31),
            theme_id=seeded["cluster"].theme_id,
            dedup_hash="dr052-fresh-stale-1",
        )
    )
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data_cutoff"] == "2026-12-31"
    assert body["why_now"]["recent_evidence_count"] == 0
    assert body["why_now"]["coverage_stale"] is True
    assert body["why_now"]["coverage_short"] is False
    assert body["why_now"]["coverage_end"] == "2026-12-20"
    assert "数据止于 2026-12-20" in body["why_now"]["note"]


@pytest.mark.asyncio
async def test_why_now_marks_short_category_coverage(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """A.2.5：同品类覆盖未完整覆盖最近窗口时标“样本区间不足”。"""
    seeded = await _seed(session)
    seeded["products"][3].coverage_end = date(2026, 12, 20)
    other_category = Category(code="other-short", name="其他品类")
    session.add(other_category)
    await session.flush()
    other_product = Product(
        itunes_track_id=30100,
        name="其他品类短期产品",
        category_id=other_category.id,
        coverage_start=date(2026, 12, 1),
        coverage_end=date(2026, 12, 25),
        is_active=True,
    )
    session.add(other_product)
    await session.flush()
    session.add(
        Evidence(
            product_id=other_product.id,
            source="appstore",
            channel="appstore",
            source_ref="fresh-short-1",
            source_url="https://example.test/review/fresh-short-1",
            rating=1,
            body=SECRET_BODY,
            summary_60="其他品类的一条证据",
            review_date=date(2026, 12, 25),
            theme_id=seeded["cluster"].theme_id,
            dedup_hash="dr052-fresh-short-1",
        )
    )
    await session.commit()
    client, _ = api

    resp = await client.get(f"/api/opportunities/{seeded['cluster'].id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data_cutoff"] == "2026-12-25"
    assert body["why_now"]["coverage_stale"] is False
    assert body["why_now"]["coverage_short"] is True
    assert body["why_now"]["coverage_end"] == "2026-12-20"
    assert "样本区间不足" in body["why_now"]["note"]
