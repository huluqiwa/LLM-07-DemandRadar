"""DR-033 需求卡页公开接口的真库集成与业务场景测试。

覆盖 spec GWT-1~4：公开快照读取、草稿/归档/缺快照 404、证据按产品分组与星级过滤、
空反证透出 null、同赛道参照候选、角度提示、Redis 单层缓存与故障降级。
"""

from __future__ import annotations

import json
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
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.pipeline.metrics import assign_gap_grade
from app.pipeline.metrics_config import get_metrics_config
from app.routers import public as public_router

SECRET_BODY = "绝不应该出现在公开需求卡接口里的评论正文" * 6


class FakeRedis:
    """内存版 Redis，记录 setex 的 TTL 便于断言缓存行为。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail_get = False
        self.fail_set = False

    async def get(self, key: str) -> str | None:
        if self.fail_get:
            raise ConnectionError("redis down")
        return self.store.get(key)

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        if self.fail_set:
            raise ConnectionError("redis down")
        self.store[key] = value
        self.ttls[key] = ttl
        return True


class BrokenRedis:
    """读写都抛错的 Redis，用于验证缓存故障时页面接口仍可用。"""

    async def get(self, key: str) -> str | None:
        raise ConnectionError("redis down")

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        raise ConnectionError("redis down")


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
    app.dependency_overrides[public_router.get_cache_client] = lambda: fake
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, fake
    finally:
        app.dependency_overrides.clear()


async def _seed(
    session: AsyncSession,
    *,
    include_version: bool = True,
    status: str = "published",
    theme_code: str = "ads_wall",
) -> dict[str, Any]:
    category = Category(code="accounting", name="记账理财")
    ads = Theme(code="ads_wall", name="开屏与会员墙", keywords=["占位甲"], priority=90)
    ui = Theme(code="ui_ux", name="界面与易用性", keywords=["占位乙"], priority=60)
    rant = Theme(code="generic_rant", name="泛化差评与情绪宣泄", keywords=["占位丙"], priority=10)
    session.add_all([category, ads, ui, rant])
    await session.flush()
    theme = {"ads_wall": ads, "ui_ux": ui, "generic_rant": rant}[theme_code]

    def product(
        track_id: int,
        name: str,
        *,
        coverage_start: date = date(2026, 11, 1),
        coverage_end: date = date(2026, 12, 20),
        is_active: bool = True,
    ) -> Product:
        return Product(
            itunes_track_id=track_id,
            name=name,
            category_id=category.id,
            coverage_start=coverage_start,
            coverage_end=coverage_end,
            is_active=is_active,
        )

    p_a = product(20001, "甲产品")
    p_b = product(20002, "乙产品")
    p_ref_low = product(20003, "丙参照低缺口")
    p_ref_null = product(20004, "丁参照无条目")
    p_inactive = product(20005, "戊停用", is_active=False)
    p_short = product(
        20006, "己覆盖不足", coverage_start=date(2026, 12, 1), coverage_end=date(2026, 12, 20)
    )
    p_high = product(20007, "庚高缺口")
    session.add_all([p_a, p_b, p_ref_low, p_ref_null, p_inactive, p_short, p_high])
    await session.flush()

    def theme_metric(pid: int, gap: float) -> dict[str, Any]:
        return {
            "theme_id": theme.id,
            "theme_code": theme.code,
            "theme_name": theme.name,
            "cnt_30d": 5,
            "theme_share": 0.25,
            "gap_score": gap,
        }

    from app.models.metrics import Snapshot

    for p, gap in ((p_ref_low, 12.5), (p_inactive, 5.0), (p_short, 4.0), (p_high, 50.0)):
        session.add(
            Snapshot(
                scope="product",
                scope_id=p.id,
                snapshot_date=date(2026, 12, 20),
                metrics={
                    "sample_sufficient": True,
                    "negative_count_30d": 20,
                    "themes": [theme_metric(p.id, gap)],
                },
            )
        )
    session.add(
        Snapshot(
            scope="product",
            scope_id=p_ref_null.id,
            snapshot_date=date(2026, 12, 20),
            metrics={"sample_sufficient": True, "negative_count_30d": 20, "themes": []},
        )
    )
    await session.flush()

    def evidence(
        product: Product, review_date: date, rating: int, summary: str, dedup: str
    ) -> Evidence:
        return Evidence(
            product_id=product.id,
            source="appstore",
            channel="appstore",
            source_ref=f"ref-{dedup}",
            source_url=f"https://itunes.apple.com/cn/review?id={dedup}",
            rating=rating,
            body=SECRET_BODY,
            summary_60=summary,
            review_date=review_date,
            theme_id=theme.id,
            dedup_hash=dedup,
        )

    e1 = evidence(p_a, date(2026, 12, 10), 2, "甲一摘要", "dr033-a1")
    e2 = evidence(p_a, date(2026, 12, 8), 1, "甲二摘要", "dr033-a2")
    e3 = evidence(p_a, date(2026, 12, 5), 1, "甲三摘要", "dr033-a3")
    e4 = evidence(p_b, date(2026, 12, 12), 2, "乙一摘要", "dr033-b1")
    e5 = evidence(p_b, date(2026, 12, 1), 5, "乙二摘要", "dr033-b2")
    session.add_all([e1, e2, e3, e4, e5])
    await session.flush()

    cluster = Cluster(
        title="草稿里的标题不应外露",
        one_liner="草稿里的定义不应外露",
        category_id=category.id,
        theme_id=theme.id,
        counter_evidence="草稿里的反证不应外露",
        status=status,
        version=1,
        gap_score=99.0,
        signal_level="A",
        trend="down",
        evidence_count=5,
        product_count=2,
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 12, 20),
    )
    session.add(cluster)
    await session.flush()
    session.add_all(
        [ClusterEvidence(cluster_id=cluster.id, evidence_id=e.id) for e in (e1, e2, e3, e4, e5)]
    )
    snapshot: dict[str, Any] = {
        "id": cluster.id,
        "title": "快照标题",
        "one_liner": "快照定义",
        "trend": "up",
        "status": "published",
        "version": 1,
        "theme_id": theme.id,
        "gap_score": 45.0,
        "scene_tags": ["不应返回的场景"],
        "category_id": category.id,
        "coverage_end": "2026-12-20",
        "published_at": "2026-12-21T03:00:00+08:00",
        "published_by": 1,
        "signal_level": "B",
        "audience_tags": ["不应返回的人群"],
        "product_count": 2,
        "coverage_start": "2026-11-01",
        "evidence_count": 5,
        "counter_evidence": None,
    }
    if include_version:
        session.add(ClusterVersion(cluster_id=cluster.id, version=1, snapshot=snapshot))
    await session.flush()
    return {
        "category": category,
        "themes": {"ads_wall": ads, "ui_ux": ui, "generic_rant": rant},
        "cluster": cluster,
        "products": {
            "a": p_a,
            "b": p_b,
            "ref_low": p_ref_low,
            "ref_null": p_ref_null,
            "inactive": p_inactive,
            "short": p_short,
            "high": p_high,
        },
        "snapshot": snapshot,
        "evidence": {"a1": e1, "a2": e2, "a3": e3, "b1": e4, "b2": e5},
    }


@pytest.mark.asyncio
async def test_cluster_detail_returns_snapshot_header_angles_refs_and_caches(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    seeded = await _seed(session)
    await session.commit()
    cluster_id = seeded["cluster"].id
    client, fake = api

    resp = await client.get(f"/api/clusters/{cluster_id}")
    assert resp.status_code == 200
    body = resp.json()
    cluster = body["cluster"]
    assert cluster["id"] == cluster_id
    assert cluster["title"] == "快照标题"
    assert cluster["one_liner"] == "快照定义"
    assert cluster["category_code"] == "accounting"
    assert cluster["category_name"] == "记账理财"
    assert cluster["theme_code"] == "ads_wall"
    assert cluster["theme_name"] == "开屏与会员墙"
    assert cluster["gap_score"] == 45.0
    assert cluster["gap_grade"] == assign_gap_grade(45.0, get_metrics_config().grade_thresholds)
    assert cluster["signal_level"] == "B"
    assert cluster["signal_label"] == "中信号"
    assert cluster["trend"] == "up"
    assert cluster["trend_label"] == "上升"
    assert cluster["evidence_count"] == 5
    assert cluster["product_count"] == 2
    assert cluster["coverage_start"] == "2026-11-01"
    assert cluster["coverage_end"] == "2026-12-20"
    assert cluster["version"] == 1
    assert "scene_tags" not in cluster
    assert "audience_tags" not in cluster
    assert "evidence_ids" not in cluster
    assert body["counter_evidence"] is None
    assert body["data_cutoff"] == "2026-12-12"
    assert isinstance(body["angles"], list) and len(body["angles"]) == 2
    refs = body["reference_products"]
    assert [item["product_id"] for item in refs] == [
        seeded["products"]["ref_null"].id,
        seeded["products"]["ref_low"].id,
    ]
    assert refs[0]["gap_score"] is None
    assert refs[0]["gap_label"] == "近 30 日无该主题负面记录"
    assert refs[0]["coverage_days"] == 50
    assert refs[1]["gap_score"] == 12.5
    assert refs[1]["theme_share"] == 0.25
    assert refs[1]["theme_name"] == "开屏与会员墙"

    raw = resp.text
    assert SECRET_BODY not in raw
    assert "不应外露" not in raw

    key = f"{get_api_config().cluster_cache_prefix}:{cluster_id}"
    assert key in fake.store
    assert fake.ttls[key] == get_api_config().cluster_cache_ttl_seconds == 300

    # 命中缓存：即使库里内容不同，仍返回缓存中的内容。
    cached_payload = resp.json()
    cached_payload["cluster"]["title"] = "缓存里的标题"
    fake.store[key] = json.dumps(cached_payload, ensure_ascii=False)
    resp2 = await client.get(f"/api/clusters/{cluster_id}")
    assert resp2.status_code == 200
    assert resp2.json()["cluster"]["title"] == "缓存里的标题"

    # 坏缓存 JSON 自动回源并修复缓存。
    fake.store[key] = "{bad json"
    resp3 = await client.get(f"/api/clusters/{cluster_id}")
    assert resp3.status_code == 200
    assert resp3.json()["cluster"]["title"] == "快照标题"
    assert fake.store[key] != "{bad json"


@pytest.mark.asyncio
async def test_cluster_detail_uses_latest_version_snapshot(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    seeded = await _seed(session)
    cluster_id = seeded["cluster"].id
    v2 = dict(seeded["snapshot"])
    v2.update({"version": 2, "title": "第二版标题", "gap_score": 20.0, "trend": None})
    session.add(ClusterVersion(cluster_id=cluster_id, version=2, snapshot=v2))
    await session.commit()
    client, _fake = api

    resp = await client.get(f"/api/clusters/{cluster_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cluster"]["version"] == 2
    assert body["cluster"]["title"] == "第二版标题"
    assert body["cluster"]["trend"] is None
    assert body["cluster"]["trend_label"] is None


@pytest.mark.asyncio
async def test_cluster_detail_degrades_when_redis_unavailable(
    session: AsyncSession,
) -> None:
    seeded = await _seed(session)
    await session.commit()

    async def _override_session():
        yield session

    app.dependency_overrides[app_db.get_session] = _override_session
    app.dependency_overrides[public_router.get_cache_client] = lambda: BrokenRedis()
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/api/clusters/{seeded['cluster'].id}")
    finally:
        app.dependency_overrides.clear()
    assert resp.status_code == 200
    assert resp.json()["cluster"]["title"] == "快照标题"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "include_version"),
    [("draft", True), ("archived", True), ("published", False)],
)
async def test_cluster_detail_hides_non_public_and_missing_snapshot(
    session: AsyncSession,
    api: tuple[AsyncClient, FakeRedis],
    status: str,
    include_version: bool,
) -> None:
    seeded = await _seed(session, status=status, include_version=include_version)
    await session.commit()
    client, fake = api

    resp = await client.get(f"/api/clusters/{seeded['cluster'].id}")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "not_found"
    assert body["message"] == "需求簇不存在"
    assert "草稿里的标题" not in resp.text
    assert fake.store == {}

    ev_resp = await client.get(f"/api/clusters/{seeded['cluster'].id}/evidence")
    assert ev_resp.status_code == 404
    assert ev_resp.json()["code"] == "not_found"
    assert "草稿里的标题" not in ev_resp.text


@pytest.mark.asyncio
async def test_cluster_detail_missing_id_and_invalid_id(
    api: tuple[AsyncClient, FakeRedis],
) -> None:
    client, _fake = api
    resp = await client.get("/api/clusters/999999")
    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"

    for bad in ("0", "-1", "abc", "9223372036854775808", "1.5"):
        bad_resp = await client.get(f"/api/clusters/{bad}")
        assert bad_resp.status_code == 422
        assert bad_resp.json()["code"] == "invalid_request"


@pytest.mark.asyncio
async def test_cluster_evidence_groups_filters_and_counts(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    seeded = await _seed(session)
    await session.commit()
    cluster_id = seeded["cluster"].id
    client, fake = api

    resp = await client.get(f"/api/clusters/{cluster_id}/evidence")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cluster_id"] == cluster_id
    assert body["page"] == 1
    assert body["size"] == get_api_config().cluster_evidence_page_size == 20
    assert body["total"] == 5
    assert body["total_pages"] == 1
    assert body["data_cutoff"] == "2026-12-12"
    assert body["rating_counts"] == {"all": 5, "1": 2, "2": 2, "3": 0, "4": 0, "5": 1}
    assert [g["product_id"] for g in body["groups"]] == [
        seeded["products"]["a"].id,
        seeded["products"]["b"].id,
    ]
    assert body["groups"][0]["product_name"] == "甲产品"
    assert body["groups"][0]["total_count"] == 3
    assert [i["summary_60"] for i in body["groups"][0]["items"]] == [
        "甲一摘要",
        "甲二摘要",
        "甲三摘要",
    ]
    assert body["groups"][1]["total_count"] == 2
    assert [i["summary_60"] for i in body["groups"][1]["items"]] == ["乙一摘要", "乙二摘要"]
    assert set(body["groups"][0]["items"][0]) == {
        "id",
        "summary_60",
        "rating",
        "review_date",
        "source_url",
    }
    assert SECRET_BODY not in resp.text

    # 星级过滤：同计数时按产品编号升序；rating_counts 仍基于全簇。
    filtered = await client.get(f"/api/clusters/{cluster_id}/evidence?rating=2")
    assert filtered.status_code == 200
    fbody = filtered.json()
    assert fbody["total"] == 2
    assert [g["product_id"] for g in fbody["groups"]] == [
        seeded["products"]["a"].id,
        seeded["products"]["b"].id,
    ]
    assert fbody["rating_counts"] == {"all": 5, "1": 2, "2": 2, "3": 0, "4": 0, "5": 1}
    assert all(i["rating"] == 2 for g in fbody["groups"] for i in g["items"])

    # 无匹配星级：200 + 空分组。
    empty = await client.get(f"/api/clusters/{cluster_id}/evidence?rating=4")
    assert empty.status_code == 200
    ebody = empty.json()
    assert ebody["groups"] == []
    assert ebody["total"] == 0
    assert ebody["total_pages"] == 0
    assert ebody["rating_counts"] == {"all": 5, "1": 2, "2": 2, "3": 0, "4": 0, "5": 1}

    # 证据接口不缓存。
    assert fake.store == {}


@pytest.mark.asyncio
async def test_cluster_evidence_pagination_and_validation(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    seeded = await _seed(session)
    await session.commit()
    cluster_id = seeded["cluster"].id
    client, _fake = api

    page1 = (await client.get(f"/api/clusters/{cluster_id}/evidence?size=2&page=1")).json()
    assert page1["total"] == 5
    assert page1["total_pages"] == 3
    assert len(page1["groups"]) == 1
    assert page1["groups"][0]["total_count"] == 3
    assert [i["summary_60"] for i in page1["groups"][0]["items"]] == ["甲一摘要", "甲二摘要"]

    page2 = (await client.get(f"/api/clusters/{cluster_id}/evidence?size=2&page=2")).json()
    assert [g["product_id"] for g in page2["groups"]] == [
        seeded["products"]["a"].id,
        seeded["products"]["b"].id,
    ]
    assert [i["summary_60"] for g in page2["groups"] for i in g["items"]] == [
        "甲三摘要",
        "乙一摘要",
    ]
    assert page2["groups"][0]["total_count"] == 3
    assert page2["groups"][1]["total_count"] == 2

    page3 = (await client.get(f"/api/clusters/{cluster_id}/evidence?size=2&page=3")).json()
    assert [i["summary_60"] for g in page3["groups"] for i in g["items"]] == ["乙二摘要"]

    beyond = (await client.get(f"/api/clusters/{cluster_id}/evidence?size=2&page=9")).json()
    assert beyond["groups"] == []
    assert beyond["total"] == 5

    for query in ("rating=0", "rating=6", "rating=x", "page=0", "size=0", "size=51"):
        bad = await client.get(f"/api/clusters/{cluster_id}/evidence?{query}")
        assert bad.status_code == 422, query
        assert bad.json()["code"] == "invalid_request"


@pytest.mark.asyncio
async def test_cluster_detail_generic_theme_has_default_angles_and_no_references(
    session: AsyncSession, api: tuple[AsyncClient, FakeRedis]
) -> None:
    """泛化情绪主题不推荐参照候选，角度回退到 default 模板。"""
    seeded = await _seed(session, theme_code="generic_rant")
    await session.commit()
    client, _fake = api

    resp = await client.get(f"/api/clusters/{seeded['cluster'].id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cluster"]["theme_code"] == "generic_rant"
    assert isinstance(body["angles"], list) and len(body["angles"]) >= 1
    assert body["reference_products"] == []
