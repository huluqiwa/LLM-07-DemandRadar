"""DR-031 榜单首页公开接口与 Redis 缓存的真库集成/业务场景测试。

测试库为 `demand_radar_test`，每用例前后清空；覆盖 GWT-1/2/4 与红线：
草稿/归档不出现、排序口径、数据截止日只来自数据库、错误统一结构与 Redis 降级。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.api_config import ApiConfig
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.theme import Cluster, ClusterVersion, Theme
from app.repositories.clusters import (
    count_published_clusters,
    get_latest_review_date,
    list_published_clusters_page,
)
from app.routers import public as public_router
from app.schemas.public import ClusterListResponse
from app.services.public_clusters import (
    build_cache_key,
    fetch_public_clusters_page,
    get_public_clusters_page,
)

CUTOFF = date(2026, 12, 22)
SECRET_BODY = "这是一段绝不应该出现在首页接口里的评论正文" * 5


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


class BrokenRedis:
    """读写都抛错的 Redis，用于验证缓存故障时不影响前台。"""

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


async def _base_seed(session: AsyncSession) -> tuple[Category, Theme, Product]:
    category = Category(code="accounting", name="记账")
    theme = Theme(code="ads_wall", name="开屏广告与会员墙", keywords=["广告"], priority=90)
    session.add_all([category, theme])
    await session.flush()
    product = Product(
        itunes_track_id=10001,
        name="测试记账",
        category_id=category.id,
        coverage_start=date(2026, 1, 1),
        coverage_end=CUTOFF,
    )
    session.add(product)
    await session.flush()
    return category, theme, product


async def _add_evidence(
    session: AsyncSession,
    *,
    product_id: int,
    theme_id: int,
    review_date: date,
    dedup: str,
    body: str = SECRET_BODY,
) -> Evidence:
    ev = Evidence(
        product_id=product_id,
        source="appstore",
        channel="appstore",
        source_ref=f"ref-{dedup}",
        source_url="https://apps.apple.com/app/id10001",
        rating=2,
        body=body,
        summary_60="摘要",
        review_date=review_date,
        theme_id=theme_id,
        dedup_hash=dedup,
    )
    session.add(ev)
    await session.flush()
    return ev


async def _add_cluster(
    session: AsyncSession,
    *,
    title: str,
    status: str = "published",
    category_id: int | None,
    theme_id: int | None,
    gap_score: Decimal | None,
    evidence_count: int | None,
    product_count: int | None = 3,
    updated_at: datetime | None = None,
    one_liner: str | None = None,
    trend: str | None = None,
    signal_level: str | None = None,
    coverage_start: date | None = None,
    coverage_end: date | None = None,
) -> Cluster:
    cluster = Cluster(
        title=title,
        one_liner=one_liner,
        category_id=category_id,
        theme_id=theme_id,
        status=status,
        version=1 if status == "published" else 0,
        gap_score=gap_score,
        trend=trend,
        signal_level=signal_level,
        evidence_count=evidence_count,
        product_count=product_count,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        updated_at=updated_at or datetime(2026, 12, 20, tzinfo=UTC),
    )
    session.add(cluster)
    await session.flush()
    if status == "published":
        published_at = updated_at or datetime(2026, 12, 20, tzinfo=UTC)
        snapshot = {
            "id": int(cluster.id),
            "title": title,
            "one_liner": one_liner,
            "category_id": category_id,
            "theme_id": theme_id,
            "scene_tags": [],
            "audience_tags": [],
            "counter_evidence": None,
            "status": "published",
            "version": int(cluster.version),
            "gap_score": str(gap_score) if gap_score is not None else None,
            "signal_level": signal_level,
            "trend": trend,
            "evidence_count": int(evidence_count or 0),
            "product_count": int(product_count or 0),
            "coverage_start": coverage_start.isoformat() if coverage_start else None,
            "coverage_end": coverage_end.isoformat() if coverage_end else None,
            "published_at": published_at.isoformat(),
            "published_by": None,
            "evidence_ids": [],
        }
        session.add(
            ClusterVersion(
                cluster_id=int(cluster.id),
                version=int(cluster.version),
                snapshot=snapshot,
                published_by=None,
                published_at=published_at,
            )
        )
        await session.flush()
    return cluster


# ---------- 仓储与排序口径（GWT-4） ----------


async def test_repository_orders_by_gap_count_time_id_and_only_published(
    session: AsyncSession,
) -> None:
    """排序严格按 design §4.5：gap → evidence_count → updated_at → id，全程 NULLS LAST。"""
    category, theme, _ = await _base_seed(session)
    # 同 gap 同证据数时按 updated_at 新到旧，再按 id 小到大
    a = await _add_cluster(
        session,
        title="A",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("50.00"),
        evidence_count=10,
        updated_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
    b = await _add_cluster(
        session,
        title="B",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("50.00"),
        evidence_count=10,
        updated_at=datetime(2026, 12, 21, tzinfo=UTC),
    )
    c = await _add_cluster(
        session,
        title="C",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("50.00"),
        evidence_count=20,
        updated_at=datetime(2026, 12, 19, tzinfo=UTC),
    )
    d = await _add_cluster(
        session,
        title="D",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("60.00"),
        evidence_count=1,
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    e = await _add_cluster(
        session,
        title="E",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=None,
        evidence_count=999,
        updated_at=datetime(2026, 12, 25, tzinfo=UTC),
    )
    f = await _add_cluster(
        session,
        title="F",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("10.00"),
        evidence_count=None,
        updated_at=datetime(2026, 12, 25, tzinfo=UTC),
    )
    g = await _add_cluster(
        session,
        title="草稿不可见",
        status="draft",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("99.00"),
        evidence_count=99,
    )
    h = await _add_cluster(
        session,
        title="归档不可见",
        status="archived",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("98.00"),
        evidence_count=98,
    )
    await session.commit()

    rows = await list_published_clusters_page(session, limit=20, offset=0)
    assert [r.id for r in rows] == [d.id, c.id, b.id, a.id, f.id, e.id]
    assert {r.id for r in rows}.isdisjoint({g.id, h.id})
    assert await count_published_clusters(session) == 6

    page2 = await list_published_clusters_page(session, limit=2, offset=2)
    assert [r.id for r in page2] == [b.id, a.id]


async def test_latest_review_date_from_evidence_and_none_when_empty(
    session: AsyncSession,
) -> None:
    """数据截止日取 max(evidence.review_date)，空库返回 None，与系统日期无关。"""
    assert await get_latest_review_date(session) is None
    _, theme, product = await _base_seed(session)
    await _add_evidence(
        session, product_id=product.id, theme_id=theme.id, review_date=date(2020, 1, 2), dedup="old"
    )
    await _add_evidence(
        session, product_id=product.id, theme_id=theme.id, review_date=date(2023, 5, 6), dedup="new"
    )
    await session.commit()
    assert await get_latest_review_date(session) == date(2023, 5, 6)


# ---------- HTTP 接口与业务场景 ----------


async def test_home_api_returns_only_published_with_cutoff_and_no_body(
    api,
    session: AsyncSession,
) -> None:
    """GWT-1/GWT-4 + 红线：返回已发布簇与数据截止日，草稿/归档/正文都不泄露。"""
    client, fake = api
    category, theme, product = await _base_seed(session)
    await _add_evidence(
        session,
        product_id=product.id,
        theme_id=theme.id,
        review_date=date(2026, 12, 21),
        dedup="e1",
    )
    await _add_evidence(
        session, product_id=product.id, theme_id=theme.id, review_date=CUTOFF, dedup="e2"
    )
    pub = await _add_cluster(
        session,
        title="已发布簇一",
        one_liner="用户普遍抱怨广告过多。",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("51.95"),
        evidence_count=12,
        product_count=4,
        trend="up",
        signal_level="A",
        coverage_start=date(2026, 1, 1),
        coverage_end=CUTOFF,
    )
    await _add_cluster(
        session,
        title="草稿绝密标题",
        status="draft",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("99.00"),
        evidence_count=99,
    )
    await _add_cluster(
        session,
        title="归档绝密标题",
        status="archived",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("98.00"),
        evidence_count=98,
    )
    await session.commit()

    resp = await client.get("/api/clusters?sort=gap&page=1")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["data_cutoff"] == "2026-12-22"
    assert payload["page"] == 1
    assert payload["size"] == 20
    assert payload["total"] == 1
    assert payload["total_pages"] == 1
    assert payload["sort"] == "gap"
    assert [i["id"] for i in payload["items"]] == [pub.id]
    item = payload["items"][0]
    assert item == {
        "id": pub.id,
        "title": "已发布簇一",
        "one_liner": "用户普遍抱怨广告过多。",
        "theme_code": "ads_wall",
        "theme_name": "开屏广告与会员墙",
        "category_code": "accounting",
        "category_name": "记账",
        "gap_score": 51.95,
        "trend": "up",
        "signal_level": "A",
        "evidence_count": 12,
        "product_count": 4,
        "coverage_start": "2026-01-01",
        "coverage_end": "2026-12-22",
    }
    assert "body" not in item
    assert SECRET_BODY not in resp.text
    assert "草稿绝密标题" not in resp.text
    assert "归档绝密标题" not in resp.text
    # 缓存 miss 写入，TTL=300
    key = build_cache_key(
        1,
        20,
        ApiConfig(
            home_page_size=20,
            list_max_page_size=50,
            list_cache_ttl_seconds=300,
            redis_timeout_seconds=0.5,
            cache_key_prefix="demandradar:public:clusters",
        ),
    )
    assert fake.ttls[key] == 300
    assert key in fake.store


async def test_draft_only_database_returns_empty_200(api, session: AsyncSession) -> None:
    """GWT-2：只有草稿簇时返回 200 空列表与截止日，不报错、不泄露草稿。"""
    client, _ = api
    category, theme, _product = await _base_seed(session)
    await _add_cluster(
        session,
        title="草稿簇",
        status="draft",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("20.00"),
        evidence_count=6,
    )
    await session.commit()
    resp = await client.get("/api/clusters")
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0
    assert body["data_cutoff"] is None
    assert "草稿簇" not in resp.text


async def test_empty_database_meta_and_clusters(api) -> None:
    """完全空库时两个接口都返回 200，截止日为 null。"""
    client, _ = api
    r = await client.get("/api/clusters")
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert r.json()["data_cutoff"] is None
    m = await client.get("/api/meta")
    assert m.status_code == 200
    assert m.json() == {"data_cutoff": None, "published_cluster_count": 0}


async def test_pagination_and_meta_counts(api, session: AsyncSession) -> None:
    """分页 total/total_pages 与 /api/meta 的已发布数一致；超页返回空 items。"""
    client, _ = api
    category, theme, product = await _base_seed(session)
    await _add_evidence(
        session, product_id=product.id, theme_id=theme.id, review_date=CUTOFF, dedup="e1"
    )
    ids = []
    for idx in range(5):
        c = await _add_cluster(
            session,
            title=f"簇{idx}",
            category_id=category.id,
            theme_id=theme.id,
            gap_score=Decimal(str(50 - idx)),
            evidence_count=5,
            updated_at=datetime(2026, 12, 20, tzinfo=UTC),
        )
        ids.append(c.id)
    await session.commit()

    r = await client.get("/api/clusters?page=2&size=2")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 5
    assert body["total_pages"] == 3
    assert body["size"] == 2
    assert [i["id"] for i in body["items"]] == ids[2:4]

    r_empty_page = await client.get("/api/clusters?page=9&size=2")
    assert r_empty_page.status_code == 200
    assert r_empty_page.json()["items"] == []
    assert r_empty_page.json()["total"] == 5

    m = await client.get("/api/meta")
    assert m.json() == {"data_cutoff": "2026-12-22", "published_cluster_count": 5}


@pytest.mark.parametrize(
    "query",
    ["?sort=hot", "?page=0", "?size=0", "?size=51", "?page=abc"],
)
async def test_invalid_query_returns_422_with_error_contract(api, query: str) -> None:
    """非法参数统一返回 {code, message, trace_id}，不泄露堆栈。"""
    client, _ = api
    resp = await client.get(f"/api/clusters{query}")
    assert resp.status_code == 422
    body = resp.json()
    assert set(body) == {"code", "message", "trace_id"}
    assert body["code"] == "invalid_request"
    assert body["trace_id"]
    assert resp.headers.get("X-Trace-Id") == body["trace_id"]
    assert "Traceback" not in resp.text


async def test_internal_error_returns_safe_error_contract(
    api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """服务内部异常返回统一 500 结构，不把原始异常/SQL 泄露给用户。"""
    client, _ = api

    async def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("secret sql detail")

    monkeypatch.setattr(public_router, "get_public_clusters_page", boom)
    resp = await client.get("/api/clusters")
    assert resp.status_code == 500
    body = resp.json()
    assert set(body) == {"code", "message", "trace_id"}
    assert body["code"] == "internal_error"
    assert "secret sql detail" not in resp.text
    assert "Traceback" not in resp.text


# ---------- Redis 缓存与降级 ----------


async def test_cache_hit_skips_database_even_if_title_changed(session: AsyncSession) -> None:
    """缓存命中直接返回旧 JSON，不再查库（TTL 内允许最多 300s 延迟）。"""
    category, theme, _ = await _base_seed(session)
    cluster = await _add_cluster(
        session,
        title="缓存里的标题",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("30.00"),
        evidence_count=6,
    )
    await session.commit()

    cfg = ApiConfig(
        home_page_size=20,
        list_max_page_size=50,
        list_cache_ttl_seconds=300,
        redis_timeout_seconds=0.5,
        cache_key_prefix="test:clusters",
    )
    fake = FakeRedis()
    first = await get_public_clusters_page(session, page=1, size=20, redis_client=fake, config=cfg)
    assert first.items[0].title == "缓存里的标题"

    # 改库后不删缓存：第二次应直接拿缓存，仍是旧标题，且不再查询数据库
    cluster.title = "数据库新标题"
    await session.commit()
    second = await get_public_clusters_page(session, page=1, size=20, redis_client=fake, config=cfg)
    assert second.items[0].title == "缓存里的标题"
    assert fake.ttls[build_cache_key(1, 20, cfg)] == 300


async def test_cache_read_failure_falls_back_to_database(
    api, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis 读写失败时仍返回 DB 结果（200），不把缓存故障抛给前台。"""
    client, _ = api
    category, theme, _ = await _base_seed(session)
    await _add_cluster(
        session,
        title="降级也要看到",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("31.00"),
        evidence_count=6,
    )
    await session.commit()

    app.dependency_overrides[public_router.get_cache_client] = lambda: BrokenRedis()
    resp = await client.get("/api/clusters")
    assert resp.status_code == 200
    assert [i["title"] for i in resp.json()["items"]] == ["降级也要看到"]


async def test_service_without_redis_reads_database(session: AsyncSession) -> None:
    """显式传 None 的 Redis 客户端时直查数据库。"""
    category, theme, _ = await _base_seed(session)
    await _add_cluster(
        session,
        title="无缓存簇",
        category_id=category.id,
        theme_id=theme.id,
        gap_score=Decimal("20.00"),
        evidence_count=6,
    )
    await session.commit()
    cfg = ApiConfig(
        home_page_size=20,
        list_max_page_size=50,
        list_cache_ttl_seconds=300,
        redis_timeout_seconds=0.5,
        cache_key_prefix="test:clusters",
    )
    page = await get_public_clusters_page(session, page=1, size=20, redis_client=None, config=cfg)
    assert page.items[0].title == "无缓存簇"


async def test_fetch_page_decodes_cache_roundtrip(session: AsyncSession) -> None:
    """响应模型经 JSON 序列化/反序列化后字段与日期仍一致。"""
    page = await fetch_public_clusters_page(session, page=1, size=20)
    assert isinstance(page, ClusterListResponse)
    assert ClusterListResponse.model_validate_json(page.model_dump_json()) == page
