"""DR-032 竞品档案页公开接口的真库集成与业务场景测试。

覆盖 spec GWT-1~5 及红线：只读快照+SQL、只返回 summary_60、不泄露 body/草稿、
样本区间不足口径、主题下钻过滤分页、404 统一错误体、Redis 缓存命中与故障降级。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.metrics import Snapshot
from app.models.theme import Theme
from app.routers import public as public_router
from app.schemas.public import ProductProfileResponse
from app.services.public_profile import (
    ProductNotFoundError,
    build_profile_cache_key,
    get_public_product_profile,
)

CUTOFF = date(2026, 12, 22)
SECRET_BODY = "绝不应该出现在公开档案接口里的评论正文" * 6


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
    """读写都抛错的 Redis，用于验证缓存故障时不影响档案接口。"""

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


async def _base_category(session: AsyncSession) -> tuple[Category, dict[str, Theme]]:
    category = Category(code="accounting", name="记账理财")
    ads = Theme(code="ads_wall", name="开屏广告与会员墙", keywords=["广告"], priority=90)
    ui = Theme(code="ui_ux", name="界面与易用性", keywords=["界面"], priority=60)
    rant = Theme(
        code="generic_rant",
        name="泛化差评与情绪宣泄",
        keywords=["垃圾"],
        priority=10,
    )
    session.add_all([category, ads, ui, rant])
    await session.flush()
    return category, {"ads_wall": ads, "ui_ux": ui, "generic_rant": rant}


async def _add_product(
    session: AsyncSession,
    *,
    track_id: int,
    name: str,
    category_id: int | None,
    coverage_start: date | None,
    coverage_end: date | None,
    avg_rating: Decimal | None = Decimal("4.50"),
    rating_count: int = 1000,
    collect_enabled: bool = True,
    is_active: bool = True,
) -> Product:
    product = Product(
        itunes_track_id=track_id,
        name=name,
        category_id=category_id,
        avg_rating=avg_rating,
        rating_count=rating_count,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        collect_enabled=collect_enabled,
        is_active=is_active,
    )
    session.add(product)
    await session.flush()
    return product


def _theme_metric(
    theme_id: int,
    code: str,
    name: str,
    *,
    cnt: int,
    share: float,
    gap: float | None,
) -> dict[str, Any]:
    return {
        "theme_id": theme_id,
        "theme_code": code,
        "theme_name": name,
        "cnt_30d": cnt,
        "theme_share": share,
        "gap_score": gap,
        "gap_grade": "中" if gap is not None else None,
    }


def _metrics(
    *,
    evidence_count: int,
    negative_count: int,
    sample_sufficient: bool,
    themes: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "evidence_count_30d": evidence_count,
        "negative_count_30d": negative_count,
        "sample_sufficient": sample_sufficient,
        "themes": themes,
    }


async def _add_snapshot(
    session: AsyncSession,
    *,
    product_id: int,
    metrics: dict[str, Any],
    snapshot_date: date = CUTOFF,
) -> Snapshot:
    snapshot = Snapshot(
        scope="product",
        scope_id=product_id,
        snapshot_date=snapshot_date,
        metrics=metrics,
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


async def _add_evidence(
    session: AsyncSession,
    *,
    product_id: int,
    theme_id: int | None,
    review_date: date,
    dedup: str,
    rating: int | None = 2,
    summary: str | None = "摘要",
    source_url: str = "https://itunes.apple.com/cn/review?id=10001&type=Purple%20Software",
    body: str = SECRET_BODY,
) -> Evidence:
    ev = Evidence(
        product_id=product_id,
        source="appstore",
        channel="appstore",
        source_ref=f"ref-{dedup}",
        source_url=source_url,
        rating=rating,
        body=body,
        summary_60=summary,
        review_date=review_date,
        theme_id=theme_id,
        dedup_hash=dedup,
    )
    session.add(ev)
    await session.flush()
    return ev


async def _seed_full_dashboard(session: AsyncSession) -> dict[str, Any]:
    """造 1 个当前产品 + 3 个同品类对照产品（含 1 个样本不足、1 个无有效主题）。"""
    category, themes = await _base_category(session)
    ads, ui, rant = themes["ads_wall"], themes["ui_ux"], themes["generic_rant"]
    current = await _add_product(
        session,
        track_id=10001,
        name="团团记账",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
        avg_rating=Decimal("4.86"),
        rating_count=115100,
    )
    peer_low = await _add_product(
        session,
        track_id=10002,
        name="鲨鱼记账",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    peer_high = await _add_product(
        session,
        track_id=10003,
        name="喵喵记账",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    peer_short = await _add_product(
        session,
        track_id=10004,
        name="样本不足记账",
        category_id=category.id,
        coverage_start=date(2026, 12, 8),
        coverage_end=CUTOFF,
        collect_enabled=False,
        is_active=False,
    )

    await _add_snapshot(
        session,
        product_id=current.id,
        metrics=_metrics(
            evidence_count=250,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(
                    ads.id, "ads_wall", "开屏广告与会员墙", cnt=75, share=0.75, gap=42.22
                ),
                _theme_metric(ui.id, "ui_ux", "界面与易用性", cnt=5, share=0.05, gap=12.0),
                _theme_metric(
                    rant.id, "generic_rant", "泛化差评与情绪宣泄", cnt=10, share=0.10, gap=99.0
                ),
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=peer_low.id,
        metrics=_metrics(
            evidence_count=120,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=30, share=0.30, gap=10.0)
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=peer_high.id,
        metrics=_metrics(
            evidence_count=120,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=50, share=0.50, gap=50.0)
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=peer_short.id,
        metrics=_metrics(
            evidence_count=50,
            negative_count=10,
            sample_sufficient=True,
            themes=[
                _theme_metric(
                    rant.id, "generic_rant", "泛化差评与情绪宣泄", cnt=10, share=1.0, gap=5.0
                )
            ],
        ),
    )

    # 当前产品原声：跨评分/日期/30 日窗口，含超长摘要、空摘要与窗口外证据
    long_summary = "超长摘要" * 20
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ads.id,
        review_date=date(2026, 12, 20),
        dedup="cur-1a",
        rating=1,
        summary="一星旧一天",
        source_url="https://example.com/review/1a",
    )
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ads.id,
        review_date=date(2026, 12, 21),
        dedup="cur-1b",
        rating=1,
        summary="一星新一天",
        source_url="https://example.com/review/1b",
    )
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ui.id,
        review_date=date(2026, 12, 22),
        dedup="cur-2",
        rating=2,
        summary=long_summary,
        source_url="https://example.com/review/2",
    )
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ads.id,
        review_date=date(2026, 12, 19),
        dedup="cur-3",
        rating=3,
        summary="三星差评",
    )
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ads.id,
        review_date=date(2026, 12, 22),
        dedup="cur-5",
        rating=5,
        summary="好评不应出现在原声",
    )
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ads.id,
        review_date=date(2026, 11, 1),
        dedup="cur-old",
        rating=1,
        summary="30 日窗口外的差评",
    )
    await _add_evidence(
        session,
        product_id=current.id,
        theme_id=ads.id,
        review_date=date(2026, 12, 22),
        dedup="cur-empty",
        rating=1,
        summary="   ",
    )
    return {
        "category": category,
        "themes": themes,
        "current": current,
        "peer_low": peer_low,
        "peer_high": peer_high,
        "peer_short": peer_short,
    }


async def test_profile_api_returns_eight_blocks_and_hides_raw_body(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """GWT-1/3/5：八块数据齐全、原声排序与来源链接正确、不泄露正文且摘要 ≤60 字。"""
    client, fake = api
    data = await _seed_full_dashboard(session)
    current = data["current"]

    resp = await client.get(f"/api/products/{current.id}/profile")
    assert resp.status_code == 200
    body = resp.json()
    payload = ProductProfileResponse.model_validate(body)

    assert payload.product.id == current.id
    assert payload.product.name == "团团记账"
    assert payload.product.category_name == "记账理财"
    assert payload.product.avg_rating == 4.86
    assert payload.product.rating_count == 115100
    assert payload.data_cutoff == CUTOFF
    assert payload.snapshot_date == CUTOFF
    assert payload.coverage_days == 52
    assert payload.sample_sufficient is True
    assert payload.sample_insufficient_reasons == []
    assert payload.evidence_count_30d == 250
    assert payload.negative_count_30d == 100
    assert payload.status_line == (
        "近 30 日共 250 条评论，其中差评 100 条；"
        "主要抱怨集中在「开屏广告与会员墙」（占差评 75.0%，缺口分 42.22）。"
    )

    # 堆叠条：缺口分降序，未归类残差补齐至 10 条
    assert [t.theme_code for t in payload.themes] == [
        "generic_rant",
        "ads_wall",
        "ui_ux",
        "unclassified",
    ]
    unclassified = payload.themes[-1]
    assert unclassified.is_unclassified is True
    assert unclassified.negative_count == 10
    assert unclassified.share == pytest.approx(0.10)

    # 原声 3 条：评分升序（1 星优先）→ 日期倒序 → id 倒序
    assert [e.summary_60 for e in payload.top_evidence] == [
        "一星新一天",
        "一星旧一天",
        "超长摘要" * 15,
    ]
    assert [e.source_url for e in payload.top_evidence] == [
        "https://example.com/review/1b",
        "https://example.com/review/1a",
        "https://example.com/review/2",
    ]
    assert [e.rating for e in payload.top_evidence] == [1, 1, 2]
    assert all(len(e.summary_60) <= 60 for e in payload.top_evidence)

    # 替代候选：同品类同主题（ads_wall）缺口更低者
    assert [(s.product_id, s.gap_score) for s in payload.substitutes] == [
        (data["peer_low"].id, 10.0)
    ]
    assert payload.substitutes[0].theme_name == "开屏广告与会员墙"

    # 功能缺口：排除 generic_rant，按缺口分降序
    assert [g.theme_id for g in payload.feature_gaps] == [
        data["themes"]["ads_wall"].id,
        data["themes"]["ui_ux"].id,
    ]
    assert payload.feature_gaps[0].gap_score == 42.22

    # 横向对照：充足按缺口分降序，样本不足排末尾
    assert [r.product_id for r in payload.comparison] == [
        data["peer_high"].id,
        current.id,
        data["peer_low"].id,
        data["peer_short"].id,
    ]
    assert payload.comparison[1].is_current is True
    short_row = payload.comparison[-1]
    assert short_row.sample_sufficient is False
    assert short_row.sample_label == "样本区间不足"
    # 已停用的产品（peer_short 同时样本不足）逐行标注停用原因，并排在最后
    assert short_row.is_active is False
    assert short_row.inactive_label == "已停用"
    assert all(
        r.is_active is True and r.inactive_label is None
        for r in payload.comparison
        if r.product_id != data["peer_short"].id
    )

    # 红线：不泄露正文/作者/向量/原始评论；下钻/档案接口都不返回 body 字段
    raw_text = resp.text
    assert SECRET_BODY not in raw_text
    for forbidden in ("author_hash", "embedding", "raw_review", '"body"'):
        assert forbidden not in raw_text

    # 缓存：key 前缀与 TTL 300 由配置驱动
    cache_key = f"demandradar:public:profile:{current.id}"
    assert cache_key in fake.store
    assert fake.ttls[cache_key] == 300


async def test_profile_api_sample_insufficient_reasons_and_status_prefix(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """GWT-2：覆盖 18 天且快照不足 → 两个原因、状态句前缀、对照表标记不足。"""
    client, _ = api
    category, themes = await _base_category(session)
    product = await _add_product(
        session,
        track_id=20001,
        name="短覆盖记账",
        category_id=category.id,
        coverage_start=date(2026, 12, 5),
        coverage_end=CUTOFF,
        collect_enabled=False,
        is_active=False,
    )
    await _add_snapshot(
        session,
        product_id=product.id,
        metrics=_metrics(
            evidence_count=20,
            negative_count=8,
            sample_sufficient=False,
            themes=[
                _theme_metric(
                    themes["ads_wall"].id,
                    "ads_wall",
                    "开屏广告与会员墙",
                    cnt=8,
                    share=1.0,
                    gap=20.0,
                )
            ],
        ),
    )
    resp = await client.get(f"/api/products/{product.id}/profile")
    assert resp.status_code == 200
    payload = ProductProfileResponse.model_validate(resp.json())
    assert payload.coverage_days == 18
    assert payload.sample_sufficient is False
    assert payload.sample_insufficient_reasons == ["coverage_lt_30d", "evidence_lt_30"]
    assert payload.status_line.startswith("样本区间不足：")
    assert payload.product.collect_enabled is False
    assert payload.product.is_active is False
    assert len(payload.comparison) == 1
    assert payload.comparison[0].is_current is True
    assert payload.comparison[0].sample_sufficient is False
    assert payload.comparison[0].sample_label == "样本区间不足"


async def test_profile_api_only_snapshot_insufficient_reason(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """覆盖 ≥30 天但快照 sample_sufficient=false → 仅 evidence_lt_30。"""
    client, _ = api
    category, themes = await _base_category(session)
    product = await _add_product(
        session,
        track_id=20002,
        name="样本少记账",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    await _add_snapshot(
        session,
        product_id=product.id,
        metrics=_metrics(
            evidence_count=25,
            negative_count=3,
            sample_sufficient=False,
            themes=[
                _theme_metric(
                    themes["ads_wall"].id, "ads_wall", "开屏广告与会员墙", cnt=3, share=1.0, gap=5.0
                )
            ],
        ),
    )
    resp = await client.get(f"/api/products/{product.id}/profile")
    assert resp.status_code == 200
    payload = ProductProfileResponse.model_validate(resp.json())
    assert payload.coverage_days == 52
    assert payload.sample_sufficient is False
    assert payload.sample_insufficient_reasons == ["evidence_lt_30"]


async def test_profile_substitutes_exclude_inactive_and_insufficient_peers(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """替代候选只列在架且样本充足的产品；对照表逐行标注不可比原因并排在后面。"""
    client, _ = api
    category, themes = await _base_category(session)
    ads = themes["ads_wall"]
    full = dict(coverage_start=date(2026, 11, 1), coverage_end=CUTOFF)

    current = await _add_product(
        session, track_id=21001, name="当前产品", category_id=category.id, **full
    )
    good = await _add_product(
        session, track_id=21002, name="合格候选", category_id=category.id, **full
    )
    inactive_low = await _add_product(
        session,
        track_id=21003,
        name="已停用低缺口",
        category_id=category.id,
        collect_enabled=False,
        is_active=False,
        **full,
    )
    active_short = await _add_product(
        session,
        track_id=21004,
        name="覆盖不足低缺口",
        category_id=category.id,
        coverage_start=date(2026, 12, 10),
        coverage_end=CUTOFF,
    )
    active_low_sample = await _add_product(
        session, track_id=21005, name="样本不足低缺口", category_id=category.id, **full
    )

    await _add_snapshot(
        session,
        product_id=current.id,
        metrics=_metrics(
            evidence_count=250,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=75, share=0.75, gap=42.22)
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=good.id,
        metrics=_metrics(
            evidence_count=120,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=30, share=0.30, gap=20.0)
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=inactive_low.id,
        metrics=_metrics(
            evidence_count=120,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=30, share=0.30, gap=5.0)
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=active_short.id,
        metrics=_metrics(
            evidence_count=120,
            negative_count=100,
            sample_sufficient=True,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=30, share=0.30, gap=1.0)
            ],
        ),
    )
    await _add_snapshot(
        session,
        product_id=active_low_sample.id,
        metrics=_metrics(
            evidence_count=25,
            negative_count=20,
            sample_sufficient=False,
            themes=[
                _theme_metric(ads.id, "ads_wall", "开屏广告与会员墙", cnt=20, share=1.0, gap=2.0)
            ],
        ),
    )

    resp = await client.get(f"/api/products/{current.id}/profile")
    assert resp.status_code == 200
    payload = ProductProfileResponse.model_validate(resp.json())

    # 替代候选只有在架且样本充足、缺口更低的“合格候选”
    assert [s.product_id for s in payload.substitutes] == [good.id]
    assert payload.substitutes[0].gap_score == 20.0

    # 对照表：在架且充足（缺口降序）→ 在架但样本不足（按 id）→ 已停用（最后）
    assert [r.product_id for r in payload.comparison] == [
        current.id,
        good.id,
        active_short.id,
        active_low_sample.id,
        inactive_low.id,
    ]
    by_id = {r.product_id: r for r in payload.comparison}
    assert by_id[active_short.id].is_active is True
    assert by_id[active_short.id].sample_label == "样本区间不足"
    assert by_id[active_low_sample.id].sample_label == "样本区间不足"
    assert by_id[inactive_low.id].is_active is False
    assert by_id[inactive_low.id].inactive_label == "已停用"
    assert by_id[good.id].is_active is True and by_id[good.id].inactive_label is None


async def test_profile_inactive_product_without_category_marks_its_own_row(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """无品类且已停用的产品：档案仍返回自己的对照行，并标注“已停用”（回退路径也要带停用标记）。"""
    client, _ = api
    _, themes = await _base_category(session)
    product = await _add_product(
        session,
        track_id=21006,
        name="无品类停用产品",
        category_id=None,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
        collect_enabled=False,
        is_active=False,
    )
    await _add_snapshot(
        session,
        product_id=product.id,
        metrics=_metrics(
            evidence_count=50,
            negative_count=10,
            sample_sufficient=True,
            themes=[
                _theme_metric(
                    themes["ads_wall"].id,
                    "ads_wall",
                    "开屏广告与会员墙",
                    cnt=10,
                    share=1.0,
                    gap=12.0,
                )
            ],
        ),
    )
    resp = await client.get(f"/api/products/{product.id}/profile")
    assert resp.status_code == 200
    payload = ProductProfileResponse.model_validate(resp.json())
    assert payload.substitutes == []
    assert len(payload.comparison) == 1
    row = payload.comparison[0]
    assert row.product_id == product.id and row.is_current is True
    assert row.is_active is False
    assert row.inactive_label == "已停用"


async def test_profile_api_no_snapshot_still_200_with_minimal_scope(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """无快照产品仍 200：snapshot_date 为空、区块空、对照仅产品行。"""
    client, _ = api
    category, _ = await _base_category(session)
    product = await _add_product(
        session,
        track_id=20003,
        name="待采集记账",
        category_id=category.id,
        coverage_start=None,
        coverage_end=None,
    )
    resp = await client.get(f"/api/products/{product.id}/profile")
    assert resp.status_code == 200
    payload = ProductProfileResponse.model_validate(resp.json())
    assert payload.snapshot_date is None
    assert payload.data_cutoff is None
    assert payload.coverage_days == 0
    assert payload.sample_sufficient is False
    assert set(payload.sample_insufficient_reasons) == {"coverage_lt_30d", "evidence_lt_30"}
    assert payload.status_line == "暂无足够数据判断该产品的主要问题。"
    assert payload.themes == []
    assert payload.top_evidence == []
    assert payload.feature_gaps == []
    assert payload.substitutes == []
    assert len(payload.comparison) == 1
    assert payload.comparison[0].product_id == product.id
    assert payload.comparison[0].top_theme_name is None


async def test_profile_api_not_found_and_invalid_id(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """产品不存在 404 统一错误体（message=产品不存在）；非整数 422。"""
    client, _ = api
    resp = await client.get("/api/products/999999/profile")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "not_found"
    assert body["message"] == "产品不存在"
    assert body["trace_id"]
    assert resp.headers["x-trace-id"] == body["trace_id"]

    bad = await client.get("/api/products/abc/profile")
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_request"

    for invalid_id in ("0", "-1", "9223372036854775808"):
        invalid = await client.get(f"/api/products/{invalid_id}/profile")
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "invalid_request"


async def test_profile_cache_hit_corruption_and_redis_failure_degrade(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """Redis 命中不穿透；坏缓存回源重查；Redis 故障降级直查数据库。"""
    client, fake = api
    data = await _seed_full_dashboard(session)
    current = data["current"]
    first = await client.get(f"/api/products/{current.id}/profile")
    assert first.status_code == 200
    assert first.json()["product"]["name"] == "团团记账"

    # 数据库改名后，缓存期内仍返回旧值，证明命中缓存
    await session.execute(
        update(Product).where(Product.id == current.id).values(name="改名后的记账")
    )
    await session.commit()
    second = await client.get(f"/api/products/{current.id}/profile")
    assert second.json()["product"]["name"] == "团团记账"

    # 坏缓存 JSON 自动回源并覆盖
    key = f"demandradar:public:profile:{current.id}"
    fake.store[key] = "{not-json"
    third = await client.get(f"/api/products/{current.id}/profile")
    assert third.status_code == 200
    assert third.json()["product"]["name"] == "改名后的记账"
    assert (
        ProductProfileResponse.model_validate_json(fake.store[key]).product.name == "改名后的记账"
    )

    # Redis 故障不影响接口
    app.dependency_overrides[public_router.get_cache_client] = lambda: BrokenRedis()
    try:
        fourth = await client.get(f"/api/products/{current.id}/profile")
        assert fourth.status_code == 200
        assert fourth.json()["product"]["name"] == "改名后的记账"
    finally:
        app.dependency_overrides[public_router.get_cache_client] = lambda: fake


async def test_profile_service_not_found_raises_and_key_uses_config(
    session: AsyncSession,
) -> None:
    """服务层找不到产品抛 ProductNotFoundError；缓存 key 使用配置前缀。"""
    from app.api_config import get_api_config

    cfg = get_api_config()
    assert build_profile_cache_key(42, cfg) == f"{cfg.profile_cache_prefix}:42"
    with pytest.raises(ProductNotFoundError):
        await get_public_product_profile(session, product_id=123456, redis_client=None)


async def test_evidence_api_theme_rating_pagination_and_unclassified(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """GWT-4：主题下钻按主题/未归类、星级过滤，日期倒序分页且不返回正文。"""
    client, _ = api
    category, themes = await _base_category(session)
    ads = themes["ads_wall"]
    product = await _add_product(
        session,
        track_id=30001,
        name="下钻测试记账",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    # ads_wall: 1 星 3 条（不同日期），2 星 1 条；另有一条未归类 1 星；ui_ux 一条
    for i, (d, rating, theme_id, summary) in enumerate(
        [
            (date(2026, 12, 10), 1, ads.id, "广告一星旧"),
            (date(2026, 12, 12), 1, ads.id, "广告一星新"),
            (date(2026, 12, 11), 1, ads.id, "广告一星中"),
            (date(2026, 12, 12), 2, ads.id, "广告二星"),
            (date(2026, 12, 12), 1, None, "未归类一星"),
            (date(2026, 12, 12), 3, themes["ui_ux"].id, "界面三星"),
        ]
    ):
        await _add_evidence(
            session,
            product_id=product.id,
            theme_id=theme_id,
            review_date=d,
            dedup=f"drill-{i}",
            rating=rating,
            summary=summary,
        )

    resp = await client.get(
        f"/api/products/{product.id}/evidence",
        params={"theme": str(ads.id), "rating": 1, "page": 1, "size": 2},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert body["total_pages"] == 2
    assert body["page"] == 1
    assert body["size"] == 2
    assert body["theme"] == ads.id
    assert body["rating"] == 1
    assert [item["summary_60"] for item in body["items"]] == ["广告一星新", "广告一星中"]
    assert SECRET_BODY not in resp.text
    assert '"body"' not in resp.text

    page2 = await client.get(
        f"/api/products/{product.id}/evidence",
        params={"theme": str(ads.id), "rating": 1, "page": 2, "size": 2},
    )
    assert [i["summary_60"] for i in page2.json()["items"]] == ["广告一星旧"]

    # 不传 rating 时返回该主题全部 4 条，按日期倒序、id 倒序
    all_ads = await client.get(
        f"/api/products/{product.id}/evidence", params={"theme": str(ads.id)}
    )
    assert all_ads.status_code == 200
    assert all_ads.json()["total"] == 4
    assert all_ads.json()["size"] == 20
    assert all_ads.json()["items"][0]["summary_60"] == "广告二星"
    assert [i["summary_60"] for i in all_ads.json()["items"][1:]] == [
        "广告一星新",
        "广告一星中",
        "广告一星旧",
    ]

    # unclassified 只返回 theme_id IS NULL 的证据
    unclassified = await client.get(
        f"/api/products/{product.id}/evidence",
        params={"theme": "unclassified", "rating": 1},
    )
    assert unclassified.status_code == 200
    assert unclassified.json()["theme"] == "unclassified"
    assert unclassified.json()["total"] == 1
    assert unclassified.json()["items"][0]["summary_60"] == "未归类一星"

    # 空结果返回 0 条与 total_pages=0
    empty = await client.get(
        f"/api/products/{product.id}/evidence",
        params={"theme": str(themes["ui_ux"].id), "rating": 5},
    )
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert empty.json()["items"] == []
    assert empty.json()["total_pages"] == 0

    # 产品不存在 404
    missing = await client.get("/api/products/999999/evidence", params={"theme": str(ads.id)})
    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"
    assert missing.json()["message"] == "产品不存在"


async def test_evidence_api_invalid_params_return_422(
    api: tuple[AsyncClient, FakeRedis], session: AsyncSession
) -> None:
    """theme/rating/page/size 非法与 size 超上限均 422。"""
    client, _ = api
    category, themes = await _base_category(session)
    product = await _add_product(
        session,
        track_id=30002,
        name="参数测试记账",
        category_id=category.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    base = f"/api/products/{product.id}/evidence"
    cases = [
        {"theme": "abc"},
        {"theme": "0"},
        {"theme": "-1"},
        {"theme": "1.5"},
        {"theme": "9223372036854775808"},
        {"theme": "9" * 5000},
        {},
        {"theme": str(themes["ads_wall"].id), "rating": 0},
        {"theme": str(themes["ads_wall"].id), "rating": 6},
        {"theme": str(themes["ads_wall"].id), "rating": "bad"},
        {"theme": str(themes["ads_wall"].id), "page": 0},
        {"theme": str(themes["ads_wall"].id), "size": 0},
        {"theme": str(themes["ads_wall"].id), "size": 51},
    ]
    for params in cases:
        resp = await client.get(base, params=params)
        assert resp.status_code == 422, f"params={params} got {resp.status_code}"
        assert resp.json()["code"] == "invalid_request"
