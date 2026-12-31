"""DR-034 搜索三分支真库集成与业务场景测试。

覆盖 GWT-1 ~ GWT-7：意图分支、SQL 聚合与证据顺序、只取已发布簇、兜底与降级、
产品档案窗口变化、搜索日志、游客纠错幂等与限流、可降级向量召回。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import db as app_db
from app.main import app
from app.models.catalog import Category, Evidence, Product
from app.models.search import IntentTerm
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.models.users import Feedback
from app.repositories import public_search as search_repo
from app.routers import public as public_router
from app.schemas.public import SearchExploreResponse, SearchVerifyResponse
from app.search_config import get_search_config
from app.search_templates import get_conclusion_templates
from app.search_terms import (
    IntentTermsSeed,
    SeedCategoryAlias,
    SeedEvaluativeTerm,
)
from app.services import public_search as search_service
from app.services.public_profile import _build_recent_theme_changes, get_public_product_profile
from app.services.public_search import get_public_search
from app.services.search_terms import seed_intent_terms

SECRET_BODY = "这段评论正文绝对不允许出现在搜索或档案响应里，重复补充足够长度用于检测。"
SECRET_MARK = "绝对不允许出现"
FALLBACK_PHRASE = "无法理解"
CUTOFF = date(2026, 12, 22)
#: 纠错防刷的全站总闸计数键（默认部署下唯一生效的闸）。
CORRECTION_GLOBAL_KEY = "demandradar:search:correction:global"


@asynccontextmanager
async def _search_config(**overrides: Any):
    """临时覆盖搜索配置（服务与路由两处同改），测试结束自动还原。"""
    patched = get_search_config().model_copy(update=overrides)
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(search_service, "get_search_config", lambda: patched)
        monkeypatch.setattr(public_router, "get_search_config", lambda: patched)
        yield patched


class FakeRedis:
    """内存版 Redis：缓存读写与窗口计数限流。

    计数键与缓存键共用同一命名空间；`expire(nx=True)` 只在键还没有过期时间时设置，
    与 Redis 7 的行为一致，用来验证“窗口不续期、但每次请求都会补上缺失的过期时间”。
    """

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.counters: dict[str, int] = {}
        self.fail_incr = False

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        self.store[key] = value
        self.ttls[key] = ttl
        return True

    async def set(
        self, key: str, value: str, ex: int | None = None, nx: bool = False
    ) -> bool | None:
        """带 NX / EX 的 SET：nx 且键已存在时返回 None，不覆盖值与过期时间。"""
        if nx and (key in self.store or key in self.counters):
            return None
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def incr(self, key: str) -> int:
        if self.fail_incr:
            raise ConnectionError("redis down")
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    async def expire(self, key: str, ttl: int, nx: bool = False) -> bool:
        """带 NX 的 EXPIRE：nx 且键已有过期时间时不改动。"""
        if nx and key in self.ttls:
            return False
        self.ttls[key] = ttl
        return True


class BrokenRateRedis(FakeRedis):
    """计数与设置过期时间都抛错的缓存，用于验证降级放行。"""

    async def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool:
        raise ConnectionError("redis down")

    async def incr(self, key: str) -> int:
        raise ConnectionError("redis down")

    async def expire(self, key: str, ttl: int, nx: bool = False) -> bool:
        raise ConnectionError("redis down")


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE cluster_version, cluster_evidence, cluster, theme_candidate, "
                    "raw_review, evidence, intent_term, feedback, search_log, favorite, watch, "
                    "export_log, user_session, product, category, theme, task_state, task_run, "
                    "snapshot, app_user RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


class _FakeEmbedder:
    """可控查询嵌入器：记录调用次数并按需返回或抛错。"""

    def __init__(self, *, vector: list[float] | None = None, fail: bool = False) -> None:
        self.calls = 0
        self.vector = vector
        self.fail = fail

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise TimeoutError("embed timeout")
        assert self.vector is not None
        return [self.vector]


class _Ref:
    """冻结主键引用，避免服务提交后 ORM 属性过期触发隐式加载。"""

    def __init__(self, obj_id: int, name: str | None = None) -> None:
        self.id = obj_id
        self.name = name


def _vector_text() -> str:
    return "[" + ",".join("1.0" if i == 0 else "0.0" for i in range(1024)) + "]"


async def _seed(session: AsyncSession) -> dict[str, Any]:
    """构造一套可验证所有分支的最小真库语料。"""
    accounting = Category(code="accounting", name="记账理财")
    notes = Category(code="notes", name="笔记与知识库")
    ads = Theme(
        code="ads_wall", name="开屏与会员墙", keywords=["开屏", "广告", "弹窗"], priority=90
    )
    pricing = Theme(
        code="pricing_vip", name="收费与会员订阅", keywords=["会员", "收费"], priority=80
    )
    crash = Theme(code="crash_perf", name="闪退卡顿与耗电", keywords=["闪退", "卡顿"], priority=85)
    privacy = Theme(code="privacy_security", name="隐私与权限", keywords=["隐私"], priority=78)
    service = Theme(code="customer_service", name="客服与售后", keywords=["客服"], priority=70)
    rant = Theme(code="generic_rant", name="泛化情绪", keywords=["垃圾"], priority=20)
    session.add_all([accounting, notes, ads, pricing, crash, privacy, service, rant])
    await session.flush()

    p1 = Product(
        itunes_track_id=20001,
        name="喵喵记账",
        category_id=accounting.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    p2 = Product(
        itunes_track_id=20002,
        name="团团记账",
        category_id=accounting.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    p3 = Product(
        itunes_track_id=20003,
        name="鲨鱼记账",
        category_id=accounting.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    p4 = Product(
        itunes_track_id=20004,
        name="随手记",
        category_id=accounting.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    p5 = Product(
        itunes_track_id=20005,
        name="笔记助手",
        category_id=notes.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
    )
    p6 = Product(
        itunes_track_id=20006,
        name="已停用记账",
        category_id=accounting.id,
        coverage_start=date(2026, 11, 1),
        coverage_end=CUTOFF,
        is_active=False,
    )
    session.add_all([p1, p2, p3, p4, p5, p6])
    await session.flush()

    session.add_all(
        [
            IntentTerm(term="广告", term_type="evaluative", weight=1.0, is_active=True),
            IntentTerm(term="闪退", term_type="evaluative", weight=1.0, is_active=True),
            IntentTerm(term="隐私", term_type="evaluative", weight=1.0, is_active=True),
            IntentTerm(term="客服", term_type="evaluative", weight=1.0, is_active=True),
            IntentTerm(
                term="记账",
                term_type="category",
                category_id=accounting.id,
                weight=1.0,
                is_active=True,
            ),
        ]
    )
    await session.flush()

    seq = {"n": 0}

    async def evidence(
        product: Product,
        theme: Theme | None,
        *,
        rating: int | None,
        review_date: date,
        summary: str,
        embedding: bool = False,
    ) -> Evidence:
        seq["n"] += 1
        tag = f"ev-{seq['n']}"
        row = Evidence(
            product_id=product.id,
            source="appstore_review",
            channel="appstore",
            source_ref=tag,
            source_url=f"https://example.com/reviews/{tag}",
            rating=rating,
            body=SECRET_BODY,
            summary_60=summary,
            review_date=review_date,
            theme_id=theme.id if theme is not None else None,
            dedup_hash=f"hash-{tag}",
        )
        session.add(row)
        await session.flush()
        if embedding:
            await session.execute(
                text("UPDATE evidence SET embedding = CAST(:vec AS vector) WHERE id = :id"),
                {"vec": _vector_text(), "id": row.id},
            )
        return row

    ev_p1_1 = await evidence(p1, ads, rating=1, review_date=date(2026, 12, 20), summary="甲摘要一")
    ev_p1_2 = await evidence(p1, ads, rating=1, review_date=date(2026, 12, 21), summary="甲摘要二")
    ev_p1_3 = await evidence(p1, ads, rating=2, review_date=date(2026, 12, 22), summary="甲摘要三")
    ev_p1_blank = await evidence(p1, ads, rating=1, review_date=date(2026, 12, 22), summary="   ")
    await evidence(p1, ads, rating=2, review_date=date(2026, 12, 10), summary="甲摘要旧")
    await evidence(p1, ads, rating=1, review_date=date(2026, 11, 1), summary="窗口外摘要")
    await evidence(p1, pricing, rating=2, review_date=date(2026, 12, 20), summary="收费摘要一")
    await evidence(p1, pricing, rating=1, review_date=date(2026, 12, 22), summary="收费摘要二")
    await evidence(p1, crash, rating=3, review_date=date(2026, 12, 21), summary="闪退摘要")
    await evidence(p1, rant, rating=1, review_date=date(2026, 12, 22), summary="泛化摘要")
    await evidence(p1, ads, rating=5, review_date=date(2026, 12, 22), summary="好评摘要")

    ev_p2_1 = await evidence(p2, ads, rating=1, review_date=date(2026, 12, 18), summary="乙摘要一")
    ev_p2_2 = await evidence(p2, ads, rating=2, review_date=date(2026, 12, 19), summary="乙摘要二")
    ev_p2_privacy = await evidence(
        p2,
        privacy,
        rating=1,
        review_date=date(2026, 12, 21),
        summary="隐私摘要",
        embedding=True,
    )
    ev_p3_1 = await evidence(p3, ads, rating=3, review_date=date(2026, 12, 22), summary="丙摘要一")
    await evidence(p5, ads, rating=1, review_date=date(2026, 12, 22), summary="丁摘要")
    await evidence(p6, ads, rating=1, review_date=date(2026, 12, 22), summary="停用摘要")

    c1 = Cluster(
        title="打开就弹窗",
        category_id=accounting.id,
        theme_id=ads.id,
        status="published",
        gap_score=51.95,
        evidence_count=10,
        product_count=3,
        signal_level="A",
        trend="up",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    c2 = Cluster(
        title="记账时总被打断",
        category_id=accounting.id,
        theme_id=ads.id,
        status="published",
        gap_score=47.27,
        evidence_count=8,
        product_count=3,
        signal_level="A",
        trend="flat",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    c3 = Cluster(
        title="会员收费太多",
        category_id=accounting.id,
        theme_id=pricing.id,
        status="published",
        gap_score=46.07,
        evidence_count=6,
        product_count=2,
        signal_level="B",
        trend="up",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    c4 = Cluster(
        title="其他较低缺口",
        category_id=accounting.id,
        theme_id=ads.id,
        status="published",
        gap_score=10.00,
        evidence_count=2,
        product_count=1,
        signal_level="C",
        trend="down",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    c_privacy = Cluster(
        title="隐私相关抱怨",
        category_id=accounting.id,
        theme_id=privacy.id,
        status="published",
        gap_score=5.00,
        evidence_count=1,
        product_count=1,
        signal_level="C",
        trend="flat",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    c_notes = Cluster(
        title="笔记同步",
        category_id=notes.id,
        theme_id=ads.id,
        status="published",
        gap_score=9.00,
        evidence_count=5,
        product_count=2,
        signal_level="B",
        trend="flat",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    c_draft = Cluster(
        title="绝对不出现在前台",
        category_id=accounting.id,
        theme_id=ads.id,
        status="draft",
        gap_score=99.99,
        evidence_count=99,
        product_count=9,
        signal_level="A",
        trend="up",
        coverage_start=date(2026, 12, 1),
        coverage_end=CUTOFF,
    )
    session.add_all([c1, c2, c3, c4, c_privacy, c_notes, c_draft])
    await session.flush()
    now = datetime.now(UTC)
    for cluster in (c1, c2, c3, c4, c_privacy, c_notes):
        cluster.version = 1
        cluster.published_at = now
        snapshot = {
            "id": int(cluster.id),
            "title": cluster.title,
            "one_liner": cluster.one_liner,
            "category_id": int(cluster.category_id),
            "theme_id": int(cluster.theme_id),
            "scene_tags": [],
            "audience_tags": [],
            "counter_evidence": None,
            "status": "published",
            "version": 1,
            "gap_score": str(cluster.gap_score) if cluster.gap_score is not None else None,
            "signal_level": cluster.signal_level,
            "trend": cluster.trend,
            "evidence_count": int(cluster.evidence_count or 0),
            "product_count": int(cluster.product_count or 0),
            "coverage_start": (
                cluster.coverage_start.isoformat() if cluster.coverage_start else None
            ),
            "coverage_end": cluster.coverage_end.isoformat() if cluster.coverage_end else None,
            "published_at": now.isoformat(),
            "published_by": None,
            "evidence_ids": [int(ev_p2_privacy.id)] if cluster is c_privacy else [],
        }
        session.add(
            ClusterVersion(
                cluster_id=int(cluster.id),
                version=1,
                snapshot=snapshot,
                published_by=None,
                published_at=now,
            )
        )
    session.add(ClusterEvidence(cluster_id=c_privacy.id, evidence_id=ev_p2_privacy.id))
    await session.commit()

    return {
        **{
            key: _Ref(obj.id, getattr(obj, "name", None))
            for key, obj in {
                "accounting": accounting,
                "notes": notes,
                "ads": ads,
                "pricing": pricing,
                "crash": crash,
                "privacy": privacy,
                "rant": rant,
                "p1": p1,
                "p2": p2,
                "p3": p3,
                "p4": p4,
                "p5": p5,
                "p6": p6,
                "c1": c1,
                "c2": c2,
                "c3": c3,
                "c4": c4,
                "c_privacy": c_privacy,
                "c_notes": c_notes,
                "c_draft": c_draft,
                "ev_p1_1": ev_p1_1,
                "ev_p1_2": ev_p1_2,
                "ev_p1_3": ev_p1_3,
                "ev_p1_blank": ev_p1_blank,
                "ev_p2_1": ev_p2_1,
                "ev_p2_2": ev_p2_2,
                "ev_p3_1": ev_p3_1,
            }.items()
        }
    }


@pytest.fixture
async def session(migrated_db: str):
    """每个用例一个干净测试库 + 独立会话。"""
    await _truncate(migrated_db)
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            s.info["test_session_factory"] = factory
            yield s
    finally:
        await engine.dispose()
        await _truncate(migrated_db)


@pytest.fixture
async def seeded(session: AsyncSession) -> dict[str, Any]:
    return await _seed(session)


@asynccontextmanager
async def _api_client(session: AsyncSession, cache: Any):
    """挂载测试会话与指定缓存 stub 的 HTTP 客户端；后台日志写入改用测试库工厂。"""
    factory = session.info.get("test_session_factory")

    async def _override_session():
        yield session

    with pytest.MonkeyPatch.context() as monkeypatch:
        if factory is not None:
            monkeypatch.setattr(search_service, "_log_session_factory", lambda: factory)
        app.dependency_overrides[app_db.get_session] = _override_session
        app.dependency_overrides[public_router.get_cache_client] = lambda: cache
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                yield client
        finally:
            app.dependency_overrides.clear()


def _digits(text_value: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text_value))


def _assert_public_payload_safe(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False)
    assert SECRET_MARK not in raw
    assert "body" not in raw
    assert "今天" not in raw
    assert "今日" not in raw
    assert FALLBACK_PHRASE not in raw


# ------------------------------------------------------------------ GWT-1 产品跳转


async def test_product_query_returns_redirect(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """GWT-1：产品名命中直接返回产品与档案跳转地址，不混入其他分支字段。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "喵喵记账"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "product"
    assert body["intent_confidence"] == 1.0
    assert body["intent_source"] == "scored"
    assert body["data_cutoff"] == "2026-12-22"
    assert body["query"] == "喵喵记账"
    assert body["product"] == {"id": seeded["p1"].id, "name": "喵喵记账"}
    assert body["redirect_url"] == f"/product/{seeded['p1'].id}?from=search"
    assert "clusters" not in body
    assert "conclusion" not in body
    _assert_public_payload_safe(body)

    row = (
        await session.execute(
            text("SELECT query, intent, result_count, user_id, ip_hash FROM search_log")
        )
    ).one()
    assert tuple(row) == ("喵喵记账", "product", 1, None, None)


# ------------------------------------------------------------------ GWT-2 验证假设


async def test_verify_hypothesis_aggregates_and_order(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """GWT-2：结论/格局/3 条最硬证据来自 SQL；仅返回已发布簇；不返回正文。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "记账 广告"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "verify_hypothesis"
    assert body["intent_confidence"] == 1.0
    assert body["intent_source"] == "scored"
    assert body["query"] == "记账 广告"
    assert body["conclusion"]["fallback"] is False
    conclusion = body["conclusion"]["text"]
    assert "记账理财" in conclusion
    assert "开屏与会员墙" in conclusion
    assert "喵喵记账" in conclusion
    # 数字只来自 SQL：3 款产品、8 条证据、最多 5 条
    assert _digits(conclusion) == {"3", "8", "5"}
    landscape = body["landscape"]["text"]
    assert "4 款在架产品" in landscape
    assert "3 款" in landscape
    assert _digits(landscape) == {"4", "3", "5"}

    evidence = body["evidence"]
    assert [item["id"] for item in evidence] == [
        seeded["ev_p1_2"].id,
        seeded["ev_p1_1"].id,
        seeded["ev_p2_1"].id,
    ]
    assert [item["rating"] for item in evidence] == [1, 1, 1]
    assert [item["review_date"] for item in evidence] == [
        "2026-12-21",
        "2026-12-20",
        "2026-12-18",
    ]
    assert all(item["summary_60"].strip() for item in evidence)
    assert all(item["source_url"].startswith("https://") for item in evidence)
    assert all(len(item["summary_60"]) <= 60 for item in evidence)
    assert all("product_name" in item for item in evidence)

    clusters = body["clusters"]
    assert [item["id"] for item in clusters[:3]] == [
        seeded["c1"].id,
        seeded["c2"].id,
        seeded["c4"].id,
    ]
    cluster_ids = {item["id"] for item in clusters}
    assert seeded["c_draft"].id not in cluster_ids
    assert seeded["c_notes"].id not in cluster_ids
    assert seeded["c_privacy"].id not in cluster_ids
    assert body["closest_clusters"] == []
    assert body["correction_enabled"] is False
    assert body["product_options"] == []
    assert body["watch_cta_enabled"] is False
    _assert_public_payload_safe(body)

    log_row = (
        await session.execute(text("SELECT query, intent, result_count FROM search_log"))
    ).one()
    assert tuple(log_row) == ("记账 广告", "verify_hypothesis", 3)


# ------------------------------------------------------------------ GWT-3 宽泛探索


async def test_explore_returns_top3_and_track_judgment(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """GWT-3：品类探索返回 Top3 已发布簇与 SQL 聚合出的赛道判断。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "记账"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "explore"
    assert body["intent_confidence"] == 0.9
    assert body["intent_source"] == "scored"
    assert body["category"] == {
        "id": seeded["accounting"].id,
        "code": "accounting",
        "name": "记账理财",
    }
    judgment = body["track_judgment"]
    assert judgment["fallback"] is False
    assert "记账理财" in judgment["text"]
    assert "开屏与会员墙" in judgment["text"]
    assert _digits(judgment["text"]) == {"5", "51.95"}
    assert [item["id"] for item in body["clusters"]] == [
        seeded["c1"].id,
        seeded["c2"].id,
        seeded["c3"].id,
    ]
    assert all(item["category_name"] == "记账理财" for item in body["clusters"])
    assert body["closest_clusters"] == []
    _assert_public_payload_safe(body)


# ------------------------------------------------------------------ GWT-4/5 低分兜底


async def test_fallback_query_returns_closest_and_options(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """GWT-4/5：未知词不空白、不输出拒答话术；给最接近 3 簇、关注按钮与纠错下拉。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "asdfgh"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "verify_hypothesis"
    assert body["intent_source"] == "fallback"
    assert body["intent_confidence"] == 0.0
    assert body["conclusion"] == {
        "text": get_conclusion_templates().render("fallback").strip(),
        "fallback": True,
    }
    assert body["landscape"] is None
    assert body["evidence"] == []
    assert body["clusters"] == []
    assert [item["id"] for item in body["closest_clusters"]] == [
        seeded["c1"].id,
        seeded["c2"].id,
        seeded["c3"].id,
    ]
    assert body["correction_enabled"] is True
    assert body["watch_cta_enabled"] is True
    options = body["product_options"]
    assert len(options) == 5
    assert {item["id"] for item in options} == {
        seeded["p1"].id,
        seeded["p2"].id,
        seeded["p3"].id,
        seeded["p4"].id,
        seeded["p5"].id,
    }
    assert seeded["p6"].id not in {item["id"] for item in options}
    _assert_public_payload_safe(body)


# ------------------------------------------------------------------ GWT-6 缺聚合降级


async def test_high_score_verify_without_aggregate_degrades(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """GWT-6：高分命中评价词但窗口内无证据，不编造数字，结论降级并给最接近 3 簇。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "客服"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "verify_hypothesis"
    assert body["intent_source"] == "scored"
    assert body["intent_confidence"] == 0.9
    assert body["conclusion"]["fallback"] is True
    assert _digits(body["conclusion"]["text"]) == set()
    assert body["landscape"] is None
    assert body["evidence"] == []
    assert body["clusters"] == []
    assert [item["id"] for item in body["closest_clusters"]] == [
        seeded["c1"].id,
        seeded["c2"].id,
        seeded["c3"].id,
    ]
    assert body["correction_enabled"] is True
    assert body["watch_cta_enabled"] is True
    assert len(body["product_options"]) == 5
    _assert_public_payload_safe(body)


async def test_length_only_verify_does_not_guess_theme(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """长句无评价词：判 verify 但无目标主题，不猜数字，给兜底文案与最接近簇（含关注/纠错入口）。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get(
            "/api/search", params={"q": "我很想知道大家平时都是怎么用这个工具的"}
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "verify_hypothesis"
    assert body["intent_source"] == "scored"
    assert body["intent_confidence"] == 0.65
    assert body["conclusion"]["fallback"] is True
    assert body["landscape"] is None
    assert body["evidence"] == []
    assert body["clusters"] == []
    assert len(body["closest_clusters"]) == 3
    assert body["correction_enabled"] is True
    assert body["watch_cta_enabled"] is True
    assert len(body["product_options"]) == 5
    _assert_public_payload_safe(body)


# ------------------------------------------------------------------ 输入校验


async def test_search_rejects_blank_and_too_long_query(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """空白与超长查询返回 422 invalid_request，不暴露内部细节。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        missing = await client.get("/api/search")
        blank = await client.get("/api/search", params={"q": "   "})
        too_long = await client.get("/api/search", params={"q": "a" * 101})
    for resp in (missing, blank, too_long):
        assert resp.status_code == 422
        body = resp.json()
        assert body["code"] == "invalid_request"
        assert "trace_id" in body
    assert FALLBACK_PHRASE not in json.dumps(blank.json(), ensure_ascii=False)


# ------------------------------------------------------------------ GWT-1 档案窗口变化


async def test_profile_contains_recent_theme_changes(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """GWT-1：档案接口新增窗口字段，排除泛化主题，只列前窗口 0 条的新增主题。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get(f"/api/products/{seeded['p1'].id}/profile")
    assert resp.status_code == 200
    body = resp.json()
    changes = body["recent_theme_changes_7d"]
    assert changes["window_start"] == "2026-12-16"
    assert changes["window_end"] == "2026-12-22"
    assert changes["previous_start"] == "2026-12-09"
    assert changes["previous_end"] == "2026-12-15"
    assert changes["items"] == [
        {
            "theme_id": seeded["pricing"].id,
            "theme_name": "收费与会员订阅",
            "recent_count": 2,
            "previous_count": 0,
        },
        {
            "theme_id": seeded["crash"].id,
            "theme_name": "闪退卡顿与耗电",
            "recent_count": 1,
            "previous_count": 0,
        },
    ]
    assert "最近 7 天新增主题变化" in changes["text"]
    assert "收费与会员订阅" in changes["text"]
    assert "闪退卡顿与耗电" in changes["text"]
    assert "今天" not in changes["text"] and "今日" not in changes["text"]
    # 覆盖区间完整：没有任何覆盖不足或数据停滞的标记
    assert changes["coverage_stale"] is False
    assert changes["coverage_short"] is False
    assert "数据止于" not in changes["text"]
    assert "覆盖自" not in changes["text"]
    _assert_public_payload_safe(body)
    # 原有八块字段仍在
    assert {"product", "status_line", "themes", "top_evidence", "comparison"} <= set(body)


async def test_profile_theme_change_marks_stale_coverage(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """产品数据止于窗口之前时不得写“暂无新增”，改为说明数据止于哪天（A.2.5 第 5 条）。"""
    await session.execute(
        text("UPDATE product SET coverage_end = :end WHERE id = :id"),
        {"end": date(2026, 12, 5), "id": seeded["p1"].id},
    )
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get(f"/api/products/{seeded['p1'].id}/profile")
    assert resp.status_code == 200
    changes = resp.json()["recent_theme_changes_7d"]
    assert changes["coverage_stale"] is True
    assert changes["coverage_short"] is False
    assert changes["items"] == []
    assert "2026-12-05" in changes["text"]
    assert "暂无新增" not in changes["text"]


async def test_profile_theme_change_flags_short_coverage(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """覆盖起点晚于上一窗口起点时保留新增项，但标注覆盖不足并给出覆盖起点。"""
    await session.execute(
        text("UPDATE product SET coverage_start = :start WHERE id = :id"),
        {"start": date(2026, 12, 12), "id": seeded["p1"].id},
    )
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get(f"/api/products/{seeded['p1'].id}/profile")
    assert resp.status_code == 200
    changes = resp.json()["recent_theme_changes_7d"]
    assert changes["coverage_stale"] is False
    assert changes["coverage_short"] is True
    assert [item["theme_name"] for item in changes["items"]] == ["收费与会员订阅", "闪退卡顿与耗电"]
    assert "2026-12-12" in changes["text"]
    assert "2026-12-22" in changes["text"]
    assert "最近 7 天新增主题变化" in changes["text"]
    assert "天数不足，以上变化仅供参考" in changes["text"]
    assert "暂无新增" not in changes["text"], "覆盖不足时不得写“暂无新增”"


async def test_profile_theme_change_short_without_new_themes(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """覆盖不足且没有新增项时，不说“暂无新增”，改说“覆盖仅 X 至 Y，天数不足，暂无法判断”。"""
    changes = await _build_recent_theme_changes(
        session,
        product_id=seeded["p4"].id,
        cutoff=CUTOFF,
        coverage_start=date(2026, 12, 19),
        coverage_end=CUTOFF,
    )
    assert changes.coverage_short is True
    assert changes.coverage_stale is False
    assert changes.items == []
    assert "2026-12-19" in changes.text
    assert "2026-12-22" in changes.text
    assert "天数不足，暂无法判断最近 7 天是否有新增主题变化" in changes.text
    assert "暂无新增" not in changes.text


async def test_profile_theme_change_flags_recent_window_gap(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """数据在最近窗口内就断了（但晚于窗口起点）：不算停滞，但最近窗口不完整，按覆盖不足标注。"""
    await session.execute(
        text("UPDATE product SET coverage_end = :end WHERE id = :id"),
        {"end": date(2026, 12, 18), "id": seeded["p1"].id},
    )
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get(f"/api/products/{seeded['p1'].id}/profile")
    changes = resp.json()["recent_theme_changes_7d"]
    assert changes["coverage_stale"] is False
    assert changes["coverage_short"] is True


async def test_profile_refetches_old_cache_without_new_field(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """旧缓存缺 recent_theme_changes_7d 时重新查库并回写，不让横幅空着。"""
    from app.api_config import get_api_config

    cache = FakeRedis()
    key = f"{get_api_config().profile_cache_prefix}:{seeded['p1'].id}"
    cache.store[key] = json.dumps({"product": {"id": seeded["p1"].id}})
    profile = await get_public_product_profile(
        session, product_id=seeded["p1"].id, redis_client=cache
    )
    assert profile.recent_theme_changes_7d.text.strip()
    assert "recent_theme_changes_7d" in cache.store[key]


async def test_profile_theme_change_skips_note_when_boundary_unknown(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """覆盖起点未知时不写参考提示（不能写出字面的 None），但覆盖不足的标记仍在。"""
    changes = await _build_recent_theme_changes(
        session,
        product_id=seeded["p1"].id,
        cutoff=CUTOFF,
        coverage_start=None,
        coverage_end=date(2026, 12, 18),
    )
    assert changes.coverage_short is True
    assert changes.coverage_stale is False
    assert "None" not in changes.text
    assert "最近 7 天新增主题变化" in changes.text
    assert "天数不足" not in changes.text, "边界不全时不写覆盖提示，只留标记"
    assert [item.theme_name for item in changes.items] == ["收费与会员订阅", "闪退卡顿与耗电"]


async def test_profile_serves_cached_entry_without_coverage_flags(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """缓存里是旧结构（没有覆盖标记字段）时照常命中：标记按“无”处理，不重新查库。"""
    from app.api_config import get_api_config

    product_id = seeded["p1"].id
    cache = FakeRedis()
    await get_public_product_profile(session, product_id=product_id, redis_client=cache)
    key = f"{get_api_config().profile_cache_prefix}:{product_id}"
    cached = json.loads(cache.store[key])
    for flag in ("coverage_stale", "coverage_short"):
        cached["recent_theme_changes_7d"].pop(flag)
    cached["status_line"] = "来自缓存的标记"
    cache.store[key] = json.dumps(cached)

    profile = await get_public_product_profile(session, product_id=product_id, redis_client=cache)
    assert profile.status_line == "来自缓存的标记"
    assert profile.recent_theme_changes_7d.coverage_stale is False
    assert profile.recent_theme_changes_7d.coverage_short is False


# ------------------------------------------------------------------ GWT-5 游客纠错


async def test_correction_create_idempotent_and_stored(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """游客纠错写入 feedback 候选池；同幂等键重复返回同一记录，不存身份或 IP。"""
    cache = FakeRedis()
    key = "11111111-2222-4333-8444-555555555555"
    payload = {
        "query": "  asdfgh  ",
        "product_id": seeded["p1"].id,
        "idempotency_key": key,
    }
    async with _api_client(session, cache) as client:
        first = await client.post(
            "/api/search/corrections", json=payload, headers={"x-forwarded-for": "10.0.0.9"}
        )
        second = await client.post(
            "/api/search/corrections", json=payload, headers={"x-forwarded-for": "10.0.0.10"}
        )
    assert first.status_code == 201
    assert second.status_code == 200
    body = first.json()
    assert body["status"] == "pending"
    assert isinstance(body["feedback_id"], int)
    assert second.json() == body

    rows = (await session.execute(text("SELECT * FROM feedback"))).mappings().all()
    assert len(rows) == 1
    row = rows[0]
    assert row["target_type"] == "search"
    assert row["target_id"] == seeded["p1"].id
    assert row["status"] == "pending"
    assert row["idempotency_key"] == key
    assert row["user_id"] is None
    assert "asdfgh" in row["content"]
    assert "喵喵记账" in row["content"]
    assert len(row["content"]) <= 500
    assert "10.0.0.9" not in row["content"]
    # 默认部署只走全站总闸：计数键不含任何地址原文，过期时间等于全站窗口
    assert set(cache.counters) == {CORRECTION_GLOBAL_KEY}
    assert all("10.0.0.9" not in redis_key for redis_key in cache.counters)
    assert cache.ttls == {CORRECTION_GLOBAL_KEY: 3600}


async def test_correction_rejects_missing_inactive_and_bad_input(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """不存在的产品 404；停用产品 422；超长请求体 422。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id, "idempotency_key": "aaaaaaaa-1111"}
    async with _api_client(session, cache) as client:
        missing = await client.post(
            "/api/search/corrections",
            json={**base, "product_id": 999999, "idempotency_key": "missing-0001"},
        )
        inactive = await client.post(
            "/api/search/corrections",
            json={**base, "product_id": seeded["p6"].id, "idempotency_key": "inactive-001"},
        )
        too_long = await client.post(
            "/api/search/corrections",
            json={**base, "query": "x" * 101, "idempotency_key": "toolong-0001"},
        )
        short_key = await client.post(
            "/api/search/corrections",
            json={**base, "idempotency_key": "short"},
        )
    assert missing.status_code == 404
    assert inactive.status_code == 422
    assert too_long.status_code == 422
    assert short_key.status_code == 422
    assert too_long.json()["code"] == "invalid_request"
    assert short_key.json()["code"] == "invalid_request"
    count = (await session.execute(text("SELECT count(*) FROM feedback"))).scalar_one()
    assert count == 0


async def _post_correction(
    client: AsyncClient, base: dict[str, Any], key: str, forwarded_for: str | None = None
) -> int:
    """提交一次纠错，返回状态码；可附带伪造或真实的转发头。"""
    headers = {"x-forwarded-for": forwarded_for} if forwarded_for is not None else {}
    resp = await client.post(
        "/api/search/corrections", json={**base, "idempotency_key": key}, headers=headers
    )
    return resp.status_code


async def test_correction_global_bucket_bounds_spoofed_sources(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """伪造转发头不再产生新限流桶：默认只有全站总闸，换头也照样被拦。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(correction_global_limit=3, correction_global_window_seconds=120),
    ):
        statuses = []
        for index in range(5):
            resp = await client.post(
                "/api/search/corrections",
                json={**base, "idempotency_key": f"spoof-key-{index:03d}"},
                headers={
                    "x-forwarded-for": f"198.51.100.{index}",
                    "x-real-ip": f"203.0.113.{index}",
                },
            )
            statuses.append(resp.status_code)
    assert statuses == [201, 201, 201, 429, 429]
    assert set(cache.counters) == {CORRECTION_GLOBAL_KEY}
    assert cache.ttls == {CORRECTION_GLOBAL_KEY: 120}


async def test_correction_per_client_bucket_uses_trusted_hop_only(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """开启按客户端闸后只按可信代理那一跳计数：前面伪造的条目不产生新桶。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(
            correction_per_client_enabled=True,
            correction_rate_limit=2,
            correction_rate_window_seconds=600,
            correction_trusted_proxy_hops=1,
            correction_global_limit=1000,
        ),
    ):
        first = await _post_correction(client, base, "client-a-0001", "198.51.100.9, 10.9.9.1")
        second = await _post_correction(client, base, "client-a-0002", "198.51.100.9, 10.9.9.1")
        forged = await _post_correction(client, base, "client-a-0003", "203.0.113.77, 10.9.9.1")
        other = await _post_correction(client, base, "client-b-0001", "198.51.100.9, 10.9.9.2")
    assert [first, second, forged, other] == [201, 201, 429, 201]
    # 全站桶 + 两个按客户端桶；键里不含任何地址原文
    assert len(cache.counters) == 3
    assert CORRECTION_GLOBAL_KEY in cache.counters
    for redis_key in cache.counters:
        assert "10.9.9.1" not in redis_key and "198.51.100.9" not in redis_key
    assert cache.ttls[CORRECTION_GLOBAL_KEY] == 3600


async def test_correction_per_client_ignores_forwarded_for_without_trusted_proxy(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """未配置可信代理时，即使开启按客户端闸也不看转发头：换头仍共用同一桶。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(
            correction_per_client_enabled=True,
            correction_rate_limit=2,
            correction_trusted_proxy_hops=0,
            correction_global_limit=1000,
        ),
    ):
        statuses = [
            await _post_correction(client, base, f"noproxy-{index:03d}", f"198.51.100.{index}")
            for index in range(4)
        ]
    assert statuses == [201, 201, 429, 429]
    # 全站桶 + 唯一的按对端地址桶
    assert len(cache.counters) == 2


async def test_correction_replay_does_not_consume_quota(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """同一幂等键重复提交不消耗额度；额度只被新的提交消耗。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(correction_global_limit=2),
    ):
        replays = [await _post_correction(client, base, "replay-key-0001") for _ in range(4)]
        second_new = await _post_correction(client, base, "replay-key-0002")
        third_new = await _post_correction(client, base, "replay-key-0003")
    assert replays == [201, 200, 200, 200]
    assert [second_new, third_new] == [201, 429]
    count = (await session.execute(text("SELECT count(*) FROM feedback"))).scalar_one()
    assert count == 2


async def test_correction_rate_limit_precedes_product_lookup(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """额度用尽后，即使产品不存在也先返回 429，不能借无效产品绕过计数。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(correction_global_limit=1),
    ):
        first = await _post_correction(client, base, "exhaust-key-0001")
        probing = await _post_correction(client, {**base, "product_id": 999999}, "exhaust-key-0002")
    assert [first, probing] == [201, 429]


async def test_correction_key_used_by_other_feedback_type_is_rejected(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """幂等键被其他类型反馈占用时返回 422，而不是串号返回别条记录或 500。"""
    session.add(
        Feedback(
            user_id=None,
            target_type="general",
            target_id=1,
            content="页面上别处的反馈",
            idempotency_key="shared-key-0001",
            status="pending",
        )
    )
    await session.flush()
    cache = FakeRedis()
    payload = {
        "query": "asdfgh",
        "product_id": seeded["p1"].id,
        "idempotency_key": "shared-key-0001",
    }
    async with _api_client(session, cache) as client:
        resp = await client.post("/api/search/corrections", json=payload)
    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_request"
    count = (
        await session.execute(text("SELECT count(*) FROM feedback WHERE target_type = 'search'"))
    ).scalar_one()
    assert count == 0


async def test_correction_rejects_out_of_range_id_and_control_chars(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """超出 bigint 的产品编号与含控制字符的查询词都是 422，不落到 500。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with _api_client(session, cache) as client:
        huge = await client.post(
            "/api/search/corrections",
            json={**base, "product_id": 2**63, "idempotency_key": "huge-id-key-0001"},
        )
        control = await client.post(
            "/api/search/corrections",
            json={**base, "query": "ab\x00cd", "idempotency_key": "control-char-0001"},
        )
    assert huge.status_code == 422
    assert control.status_code == 422
    count = (await session.execute(text("SELECT count(*) FROM feedback"))).scalar_one()
    assert count == 0


async def test_correction_redis_failure_fails_open(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """缓存读写故障时防刷闸放行，不把基础设施故障变成对用户的拒绝。"""
    broken = BrokenRateRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with _api_client(session, broken) as client:
        resp = await client.post(
            "/api/search/corrections",
            json={**base, "idempotency_key": "degraded-rate-key-001"},
            headers={"x-forwarded-for": "10.2.2.2"},
        )
    assert resp.status_code == 201


class _GlobalIncrFails(FakeRedis):
    """只有全站总闸的计数会失败的缓存：验证按客户端闸通过后的降级。"""

    async def incr(self, key: str) -> int:
        if key == CORRECTION_GLOBAL_KEY:
            raise ConnectionError("redis down")
        return await super().incr(key)


async def test_correction_global_counter_failure_fails_open(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """按客户端闸通过后全站计数出错：放行而不是报错。"""
    cache = _GlobalIncrFails()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(correction_per_client_enabled=True, correction_trusted_proxy_hops=1),
    ):
        status = await _post_correction(
            client, base, "global-fail-key-01", "198.51.100.9, 10.9.9.1"
        )
    assert status == 201


async def test_correction_client_gate_rejections_do_not_drain_global_bucket(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """单个来源超限后被拒的请求不占用全站额度：别的访客仍能用完全站额度。

    可信跳数为 1 时按转发链最后一跳（网关写入的真实地址）计数，所以三个来源的最后一跳各不相同。
    """
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(
            correction_per_client_enabled=True,
            correction_rate_limit=1,
            correction_trusted_proxy_hops=1,
            correction_global_limit=2,
        ),
    ):
        abuser = [
            await _post_correction(
                client, base, f"abuser-key-{index:04d}", "198.51.100.66, 10.9.9.66"
            )
            for index in range(3)
        ]
        assert abuser == [201, 429, 429]
        assert cache.counters[CORRECTION_GLOBAL_KEY] == 1, "被拒的请求不应计入全站额度"
        visitors = [
            await _post_correction(
                client, base, f"visitor-key-{index:04d}", f"203.0.113.5, 10.9.9.{index}"
            )
            for index in range(2)
        ]
    assert visitors == [201, 429]
    assert cache.counters[CORRECTION_GLOBAL_KEY] == 3


async def test_correction_per_client_two_trusted_hops(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """可信跳数为 2 时按倒数第二跳计数：最前面的伪造条目换多少个都是同一个桶。"""
    cache = FakeRedis()
    base = {"query": "asdfgh", "product_id": seeded["p1"].id}
    async with (
        _api_client(session, cache) as client,
        _search_config(
            correction_per_client_enabled=True,
            correction_rate_limit=2,
            correction_trusted_proxy_hops=2,
            correction_global_limit=1000,
        ),
    ):
        same_client = [
            await _post_correction(
                client,
                base,
                f"two-hop-key-{index:04d}",
                f"198.51.100.{index}, 203.0.113.9, 10.9.9.1",
            )
            for index in range(3)
        ]
        other_client = await _post_correction(
            client, base, "two-hop-key-0004", "198.51.100.9, 203.0.113.8, 10.9.9.1"
        )
    assert same_client == [201, 201, 429]
    assert other_client == 201


async def test_correction_rejects_unsafe_characters_without_server_error(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """孤立代理项、双向控制符进不了候选池（422 而非 500）；正常的 emoji 与阿拉伯文照常受理。"""
    cache = FakeRedis()
    product_id = seeded["p1"].id
    json_headers = {"Content-Type": "application/json"}

    def _ascii_body(**fields: Any) -> bytes:
        # 孤立代理项无法按 UTF-8 发送：json.dumps 默认把它转义成 ASCII 安全的 \uXXXX
        return json.dumps({"product_id": product_id, **fields}).encode("ascii")

    async with _api_client(session, cache) as client:
        surrogate = await client.post(
            "/api/search/corrections",
            content=_ascii_body(query="ab\ud800cd", idempotency_key="surrogate-key-001"),
            headers=json_headers,
        )
        bidi = await client.post(
            "/api/search/corrections",
            content=_ascii_body(query="ab\u202ecd", idempotency_key="bidi-override-0001"),
            headers=json_headers,
        )
        bad_key = await client.post(
            "/api/search/corrections",
            content=_ascii_body(query="asdfgh", idempotency_key="bad\ud800key-0001"),
            headers=json_headers,
        )
        emoji = await client.post(
            "/api/search/corrections",
            json={
                "query": "ok\U0001f469\u200d\U0001f4bb",
                "product_id": product_id,
                "idempotency_key": "emoji-seq-key-0001",
            },
        )
        arabic = await client.post(
            "/api/search/corrections",
            json={
                "query": "\u062a\u0637\u0628\u064a\u0642 \u062c\u064a\u062f",
                "product_id": product_id,
                "idempotency_key": "arabic-text-key-01",
            },
        )
    assert [surrogate.status_code, bidi.status_code, bad_key.status_code] == [422, 422, 422]
    for rejected in (surrogate, bidi, bad_key):
        assert rejected.json()["code"] == "invalid_request"
    assert [emoji.status_code, arabic.status_code] == [201, 201]
    rows = (await session.execute(text("SELECT content FROM feedback ORDER BY id"))).scalars().all()
    assert len(rows) == 2
    assert all("\u202e" not in row and "\ud800" not in row for row in rows)
    # 三个被拒的请求在防刷闸之前就返回，不消耗全站额度；只有两条合法提交计数
    assert cache.counters == {CORRECTION_GLOBAL_KEY: 2}


# ------------------------------------------------------------------ 搜索日志与降级


async def test_search_log_write_failure_does_not_block(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """搜索日志写入失败只记 warning，响应正常返回且会话可继续使用。"""

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("log sink down")

    monkeypatch.setattr(search_repo, "add_search_log", _boom)
    result = await get_public_search(session, raw_query="记账")
    assert isinstance(result, SearchExploreResponse)
    assert result.intent == "explore"
    assert [item.id for item in result.clusters] == [
        seeded["c1"].id,
        seeded["c2"].id,
        seeded["c3"].id,
    ]
    count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 0


# ------------------------------------------------------------------ Hotfix C 性能（D17-P5）


async def test_reference_inputs_cached_between_searches(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """产品/品类/词表/主题参考表在 TTL 内只查一次；reset 后重查；TTL=0 时每次都查。"""
    calls = 0
    original = search_repo.list_products_for_matching

    async def _counting(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(search_repo, "list_products_for_matching", _counting)
    async with _search_config(reference_cache_ttl_seconds=30):
        await get_public_search(session, raw_query="记账")
        await get_public_search(session, raw_query="记账 广告")
        assert calls == 1, "同一 TTL 窗口内参考表只应加载一次"
        search_service.reset_reference_cache()
        await get_public_search(session, raw_query="记账")
        assert calls == 2, "清空缓存后应重新加载"
    async with _search_config(reference_cache_ttl_seconds=0):
        await get_public_search(session, raw_query="记账")
        await get_public_search(session, raw_query="记账")
        assert calls == 4, "TTL 为 0 时每次搜索都直查数据库"


async def test_reference_reload_is_single_flight(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """缓存过期时同一进程只让一个请求查库重建，其余并发请求复用同一次结果。"""
    calls = 0
    original = search_repo.list_products_for_matching

    async def _slow_counting(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return await original(*args, **kwargs)

    monkeypatch.setattr(search_repo, "list_products_for_matching", _slow_counting)
    factory = session.info["test_session_factory"]

    async def _one_search() -> str:
        async with factory() as own_session:
            result = await get_public_search(own_session, raw_query="记账")
        return result.intent

    async with _search_config(reference_cache_ttl_seconds=30):
        results = await asyncio.gather(*(_one_search() for _ in range(8)))
    assert results == ["explore"] * 8
    assert calls == 1, "8 个并发请求同时遇到缓存为空时只应触发一次参考表加载"


async def test_vector_recall_releases_db_connection_before_embedding(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """等待嵌入服务前先回滚读事务释放数据库连接（否则 200 并发会耗尽连接池）。"""
    events: list[str] = []
    original_rollback = session.rollback

    async def _spy_rollback() -> None:
        events.append("rollback")
        await original_rollback()

    class _SpyEmbedder:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            events.append("embed")
            return [[1.0 if index == 0 else 0.0 for index in range(1024)]]

    monkeypatch.setattr(session, "rollback", _spy_rollback)
    rows = await search_service._vector_recall(
        session, query="记账", cfg=get_search_config(), embedder=_SpyEmbedder()
    )
    assert events[:2] == ["rollback", "embed"], "必须先释放连接再等待嵌入"
    assert isinstance(rows, list)


async def test_search_api_writes_log_in_background(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """搜索接口把日志写入放在响应之后的后台任务（独立会话），响应返回时首条日志已落库。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "记账"})
    assert resp.status_code == 200
    assert resp.json()["intent"] == "explore"
    row = (await session.execute(text("SELECT query, intent, result_count FROM search_log"))).one()
    assert row == ("记账", "explore", 3)


async def test_search_api_releases_db_connection_before_background_log(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """搜索接口算完就结束读事务：响应与后台日志阶段不再占着本请求的数据库连接。"""
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "记账"})
    assert resp.status_code == 200
    assert session.in_transaction() is False, "请求结束后会话不应还开着只读事务（连接已归还连接池）"


async def test_search_log_buffer_batches_writes(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """密集搜索日志先进内存缓冲：首条立即落库，其余攒批合并写一次（慢盘下不打满连接池）。"""
    opened = 0
    real_factory = session.info["test_session_factory"]

    def _counting_factory() -> Any:
        nonlocal opened
        opened += 1
        return real_factory

    monkeypatch.setattr(search_service, "_log_session_factory", _counting_factory)
    for index in range(30):
        await search_service.record_search_log(
            query=f"批量查询{index}", intent="explore", result_count=1
        )
    assert opened == 1, "只有首条（距上次落库超过间隔）立即落库"
    count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 1

    await search_service.flush_search_log_buffer()
    assert opened == 2, "剩余缓冲合并写一次"
    count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 30


async def test_search_log_background_writer_failure_is_swallowed(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """后台日志写入抛错时只记 warning，不影响搜索响应与后续请求。"""

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("log sink down")

    monkeypatch.setattr(search_repo, "add_search_log", _boom)
    cache = FakeRedis()
    async with _api_client(session, cache) as client:
        resp = await client.get("/api/search", params={"q": "记账"})
        again = await client.get("/api/search", params={"q": "记账 广告"})
    assert resp.status_code == 200 and again.status_code == 200
    # 失败批次被丢弃不影响响应；缓冲里剩下的记录用强制落库也不会抛错
    await search_service.flush_search_log_buffer()
    count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 0


async def test_search_log_periodic_flush_loop_writes_remaining_batch(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """低流量下没有新搜索时，定时落库任务也会在一个间隔内把缓冲里的日志写入数据库。"""
    factory = session.info["test_session_factory"]
    monkeypatch.setattr(search_service, "_log_session_factory", lambda: factory)
    async with _search_config(
        search_log_flush_interval_seconds=0.3,
        search_log_flush_batch=200,
        search_log_max_buffer=5000,
    ) as cfg:
        await search_service.record_search_log(query="第一条", intent="explore", result_count=1)
        # 模拟“刚落过库”：紧接的第二条留在缓冲里，只能等定时任务
        search_service._log_last_flush = time.monotonic()  # noqa: SLF001
        await search_service.record_search_log(query="第二条", intent="explore", result_count=1)
        assert len(search_service._log_buffer) == 1  # noqa: SLF001
        count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
        assert count == 1
        task = asyncio.create_task(search_service.search_log_flush_loop(config=cfg))
        try:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                count = (
                    await session.execute(text("SELECT count(*) FROM search_log"))
                ).scalar_one()
                if count == 2:
                    break
                await asyncio.sleep(0.05)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        assert count == 2, "定时任务应把缓冲中的第二条日志落库"


async def test_search_log_lifespan_starts_loop_and_flushes_on_shutdown(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """应用 lifespan 启动定时任务，停机时把缓冲里剩余的日志写完。"""
    factory = session.info["test_session_factory"]
    monkeypatch.setattr(search_service, "_log_session_factory", lambda: factory)
    async with _search_config(search_log_flush_interval_seconds=30.0):
        async with app.router.lifespan_context(app):
            await search_service.record_search_log(query="停机前", intent="explore", result_count=1)
            search_service._log_last_flush = time.monotonic()  # noqa: SLF001
            await search_service.record_search_log(
                query="停机前二", intent="explore", result_count=1
            )
            assert len(search_service._log_buffer) == 1  # noqa: SLF001
        count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 2, "停机时应把缓冲里剩余的一条日志写出"


async def test_search_log_flush_caps_batch_and_counts_drops(
    session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """每批最多 search_log_flush_batch 条并循环写完；缓冲满则丢弃并计数。"""
    opened = 0
    real_factory = session.info["test_session_factory"]

    def _counting_factory() -> Any:
        nonlocal opened
        opened += 1
        return real_factory

    monkeypatch.setattr(search_service, "_log_session_factory", _counting_factory)
    # 阶段 1：写锁被占用时缓冲可攒到超过一批；放锁后按每批 2 条分两次事务写完
    async with _search_config(
        search_log_flush_interval_seconds=60.0,
        search_log_flush_batch=2,
        search_log_max_buffer=10,
    ) as cfg:
        await search_service.record_search_log(query="首条", intent="explore", result_count=1)
        opened_after_first = opened
        search_service._log_last_flush = time.monotonic()  # noqa: SLF001
        lock = search_service._log_flush_lock_for_loop()
        await lock.acquire()
        try:
            await search_service.record_search_log(query="a", intent="explore", result_count=1)
            await search_service.record_search_log(query="b", intent="explore", result_count=1)
            await search_service.record_search_log(query="c", intent="explore", result_count=1)
        finally:
            lock.release()
        assert len(search_service._log_buffer) == 3  # noqa: SLF001
        await search_service.flush_search_log_buffer(config=cfg)
        assert len(search_service._log_buffer) == 0  # noqa: SLF001
        assert opened - opened_after_first == 2, "3 条缓冲按每批 2 条分两次事务写完"
        count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 4, "首条 + 缓冲里的 3 条"

    # 阶段 2：缓冲达到上限后继续来的日志被丢弃并计数（不无限增长）
    async with _search_config(
        search_log_flush_interval_seconds=60.0,
        search_log_flush_batch=10,
        search_log_max_buffer=3,
    ) as cfg:
        search_service._log_last_flush = time.monotonic()  # noqa: SLF001
        await search_service.record_search_log(query="x", intent="explore", result_count=1)
        await search_service.record_search_log(query="y", intent="explore", result_count=1)
        await search_service.record_search_log(query="z", intent="explore", result_count=1)
        await search_service.record_search_log(query="被丢1", intent="explore", result_count=1)
        await search_service.record_search_log(query="被丢2", intent="explore", result_count=1)
        assert search_service._log_dropped == 2  # noqa: SLF001
        assert len(search_service._log_buffer) == 3  # noqa: SLF001
        await search_service.flush_search_log_buffer(config=cfg)
        count = (await session.execute(text("SELECT count(*) FROM search_log"))).scalar_one()
    assert count == 7, "首条 + 阶段 1 的 3 条 + 阶段 2 的 3 条（被丢的 2 条不写）"


async def test_search_log_cancelled_flush_requeues_batch(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写库中途被停机取消时，本批日志放回缓冲队首，交给停机收尾再写一次。"""
    cfg = get_search_config().model_copy(update={"search_log_flush_interval_seconds": 60.0})
    search_service._log_last_flush = time.monotonic()  # noqa: SLF001
    await search_service.record_search_log(
        query="待重写", intent="explore", result_count=1, config=cfg
    )
    assert len(search_service._log_buffer) == 1  # noqa: SLF001

    class _CancelledSession:
        async def __aenter__(self) -> _CancelledSession:
            return self

        async def __aexit__(self, *args: Any) -> bool:
            return False

        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            raise asyncio.CancelledError

        async def commit(self) -> None:
            return None

    monkeypatch.setattr(search_service, "_log_session_factory", lambda: _CancelledSession)
    with pytest.raises(asyncio.CancelledError):
        await search_service._flush_search_log_buffer(config=cfg)
    assert len(search_service._log_buffer) == 1  # noqa: SLF001
    assert search_service._log_buffer[0][0] == "待重写"  # noqa: SLF001


async def test_search_api_returns_200_when_embedder_unavailable(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """嵌入服务不可用时搜索仍返回 200（可降级向量召回不影响主链路）。"""
    cache = FakeRedis()

    async def _broken_embedder() -> Any:
        return _FakeEmbedder(fail=True)

    app.dependency_overrides[public_router.get_search_embedder] = _broken_embedder
    try:
        async with _api_client(session, cache) as client:
            resp = await client.get("/api/search", params={"q": "记账 广告"})
    finally:
        app.dependency_overrides.pop(public_router.get_search_embedder, None)
    assert resp.status_code == 200
    assert resp.json()["intent"] == "verify_hypothesis"


# ------------------------------------------------------------------ 种子灌库与约束


async def test_seed_intent_terms_idempotent_and_keeps_manual_changes(
    session: AsyncSession,
) -> None:
    """CLI 灌库只插缺失项；重复执行不覆盖已有行的 weight/is_active。"""
    category = Category(code="accounting", name="记账理财")
    session.add(category)
    await session.commit()
    seed = IntentTermsSeed(
        evaluative=[SeedEvaluativeTerm(term="新词甲", weight=0.8)],
        category_aliases=[SeedCategoryAlias(term="新别名甲", category_code="accounting")],
    )
    first = await seed_intent_terms(session, seed=seed)
    assert first.inserted_evaluative == 1
    assert first.inserted_category == 1
    assert first.skipped_existing == 0
    second = await seed_intent_terms(session, seed=seed)
    assert second.inserted_evaluative == 0
    assert second.inserted_category == 0
    assert second.skipped_existing == 2

    await session.execute(
        text(
            "UPDATE intent_term SET is_active = false, weight = 0.5 "
            "WHERE term_type = 'evaluative' AND term = '新词甲'"
        )
    )
    await session.commit()
    third = await seed_intent_terms(session, seed=seed)
    assert third.skipped_existing == 2
    row = (
        await session.execute(
            text(
                "SELECT is_active, weight FROM intent_term "
                "WHERE term_type = 'evaluative' AND term = '新词甲'"
            )
        )
    ).one()
    assert row.is_active is False
    assert float(row.weight) == 0.5


async def test_seed_intent_terms_rejects_unknown_category(session: AsyncSession) -> None:
    """别名指向未知品类编码时整体失败且不写入。"""
    seed = IntentTermsSeed(
        evaluative=[SeedEvaluativeTerm(term="新词乙", weight=1.0)],
        category_aliases=[SeedCategoryAlias(term="新别名乙", category_code="no_such_code")],
    )
    with pytest.raises(ValueError):
        await seed_intent_terms(session, seed=seed)
    count = (await session.execute(text("SELECT count(*) FROM intent_term"))).scalar_one()
    assert count == 0


async def test_intent_term_constraints(session: AsyncSession) -> None:
    """表约束：评价词不可挂品类、品类词必挂、权重越界拒绝。"""
    from sqlalchemy.exc import IntegrityError

    category = Category(code="accounting", name="记账理财")
    session.add(category)
    await session.commit()
    category_id = category.id

    session.add(
        IntentTerm(
            term="坏词一",
            term_type="evaluative",
            category_id=category_id,
            weight=1.0,
        )
    )
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()

    session.add(IntentTerm(term="坏词二", term_type="category", weight=1.0))
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()

    session.add(
        IntentTerm(
            term="坏词三",
            term_type="category",
            category_id=category_id,
            weight=0.0,
        )
    )
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


# ------------------------------------------------------------------ 向量补充召回


async def test_vector_repo_returns_nearest_published_cluster(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """pgvector 补充召回：最近证据归并到已发布簇，余弦相似度接近 1。"""
    scores = await search_repo.list_vector_cluster_scores(
        session,
        vector_text=_vector_text(),
        top_evidence=50,
        limit=50,
    )
    assert scores
    assert scores[0][0] == seeded["c_privacy"].id
    assert scores[0][1] > 0.99


async def test_embedder_not_called_when_enough_candidates(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """结构化+trgm 已够 3 个候选簇时，不调用嵌入服务。"""
    fake = _FakeEmbedder(fail=True)
    result = await get_public_search(session, raw_query="记账 广告", embedder=fake)
    assert isinstance(result, SearchVerifyResponse)
    assert fake.calls == 0
    assert [item.id for item in result.clusters[:3]] == [
        seeded["c1"].id,
        seeded["c2"].id,
        seeded["c4"].id,
    ]


async def test_vector_failure_is_skipped_without_breaking_search(
    session: AsyncSession, seeded: dict[str, Any]
) -> None:
    """候选取不足时尝试一次向量补充；超时/异常跳过，主链路仍返回可用结果。"""
    fake = _FakeEmbedder(fail=True)
    result = await get_public_search(session, raw_query="隐私", embedder=fake)
    assert isinstance(result, SearchVerifyResponse)
    assert fake.calls == 1
    assert result.conclusion.fallback is False
    assert len(result.evidence) == 1
    assert [item.id for item in result.clusters] == [seeded["c_privacy"].id]
    assert result.landscape is not None
    assert "隐私与权限" in result.conclusion.text
    # 跳过向量后仍可写入日志
    assert result.query == "隐私"


async def test_profile_cache_key_uses_configured_prefix(seeded: dict[str, Any]) -> None:
    """辅助断言：配置前缀存在，避免缓存键硬编码漂移。"""
    from app.api_config import get_api_config

    assert get_api_config().profile_cache_prefix
    assert get_search_config().recent_days == 7
    assert seeded["p1"].name == "喵喵记账"
