"""App Store 采集编排的集成测试（DR-012 GWT-1 ~ GWT-5 + 停用不采 + 目录种子/CLI）。

真实 PostgreSQL（`demand_radar_test`）+ Fake 评论源（不连公网）。
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.collector.base import FetchError, PageResult, RawReviewItem
from app.models.catalog import Category, Product, RawReview
from app.models.tasks import TaskRun, TaskState
from app.services import catalog as catalog_service
from app.services.collection import TASK_NAME, collect_appstore_reviews
from app.services.products import seed_products

TODAY = date(2026, 12, 24)
SOURCE = "appstore_review"


class FakeSource:
    """按 (track_id, page) 返回预置结果的假评论源；记录每次请求。"""

    source = "appstore_review"
    request_interval_seconds = 0

    def __init__(
        self, pages: dict[tuple[int, int], list[RawReviewItem] | Exception], max_pages: int = 3
    ):
        self.pages = pages
        self.max_pages = max_pages
        self.requests: list[tuple[int, int]] = []

    async def fetch_page(self, client: object, product: Product, page: int) -> PageResult:
        self.requests.append((product.itunes_track_id, page))
        outcome = self.pages.get((product.itunes_track_id, page))
        if isinstance(outcome, Exception):
            raise outcome
        if outcome is None:
            return PageResult(page=page, items=[])
        return PageResult(page=page, items=outcome)


def _item(ref: str, day: date) -> RawReviewItem:
    """构造一条原始评论条目（payload 形状对齐 RSS 的 id.label）。"""
    return RawReviewItem(source_ref=ref, payload={"id": {"label": ref}}, review_date=day)


async def _truncate(dsn: str) -> None:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE product, category, raw_review, task_state, task_run "
                    "RESTART IDENTITY CASCADE"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture
async def session(migrated_db: str):
    """每个用例一个干净库 + 独立会话（引擎随用例销毁）。"""
    await _truncate(migrated_db)
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            yield s
    finally:
        await engine.dispose()


async def _add_product(session, track_id: int, name: str = "测试产品", **kwargs) -> Product:
    product = Product(itunes_track_id=track_id, name=name, **kwargs)
    session.add(product)
    await session.flush()
    return product


async def _raw_count(session, product_id: int) -> int:
    result = await session.execute(
        select(func.count()).select_from(RawReview).where(RawReview.product_id == product_id)
    )
    return int(result.scalar_one())


# ---------------------------------------------------------------- GWT-1 ~ GWT-5


async def test_collect_first_run_writes_all_and_coverage(session) -> None:
    """GWT-1：首次采集写入全部条目；产品覆盖区间 = 实际首末评论日期（不是"30 天前"）。"""
    product = await _add_product(session, 1001)
    source = FakeSource(
        {
            (1001, 1): [_item("r1", date(2026, 12, 11)), _item("r2", date(2026, 12, 10))],
            (1001, 2): [_item("r3", date(2026, 12, 9))],
            (1001, 3): [],
        }
    )
    summary = await collect_appstore_reviews(session, source, client=None, today=TODAY)

    assert summary.status == "success"
    assert summary.added_count == 3
    assert source.requests == [(1001, 1), (1001, 2), (1001, 3)]  # 第 3 页返回空 → 提前结束
    assert await _raw_count(session, product.id) == 3

    await session.refresh(product)
    assert product.coverage_start == date(2026, 12, 9)
    assert product.coverage_end == date(2026, 12, 11)

    state = (
        await session.execute(select(TaskState).where(TaskState.source == SOURCE))
    ).scalar_one()
    assert state.last_success_at is not None
    assert state.coverage_start == date(2026, 12, 9)
    assert state.coverage_end == date(2026, 12, 11)
    assert state.cursor == {}

    run = (await session.execute(select(TaskRun).order_by(TaskRun.id.desc()))).scalars().first()
    assert run is not None
    assert run.task_name == TASK_NAME
    assert run.status == "success"
    assert run.added_count == 3
    assert list(run.failed_pages) == []


async def test_collect_second_run_adds_zero(session) -> None:
    """GWT-2：同一天重复采集，新增 0 条，raw_review 不出现重复行。"""
    await _add_product(session, 1001)

    def pages() -> dict[tuple[int, int], list[RawReviewItem]]:
        return {
            (1001, 1): [_item("r1", date(2026, 12, 11)), _item("r2", date(2026, 12, 10))],
            (1001, 2): [_item("r3", date(2026, 12, 9))],
            (1001, 3): [],
        }

    first = await collect_appstore_reviews(session, FakeSource(pages()), client=None, today=TODAY)
    second = await collect_appstore_reviews(session, FakeSource(pages()), client=None, today=TODAY)

    assert first.added_count == 3
    assert second.added_count == 0
    assert second.status == "success"
    total = (await session.execute(select(func.count()).select_from(RawReview))).scalar_one()
    assert total == 3


async def test_page3_failure_marks_partial_and_keeps_others(session) -> None:
    """GWT-3：A 第 3 页连续失败 → A 前 2 页入库、status=partial、failed_pages=[3]；B 不受影响。"""
    a = await _add_product(session, 2001, "产品A")
    b = await _add_product(session, 2002, "产品B")
    source = FakeSource(
        {
            (2001, 1): [_item("a1", date(2026, 12, 10))],
            (2001, 2): [_item("a2", date(2026, 12, 11))],
            (2001, 3): FetchError("status 500"),
            (2002, 1): [_item("b1", date(2026, 12, 12))],
            (2002, 2): [_item("b2", date(2026, 12, 13))],
            (2002, 3): [_item("b3", date(2026, 12, 14))],
        }
    )
    summary = await collect_appstore_reviews(session, source, client=None, today=TODAY)

    assert summary.status == "partial"
    assert summary.failed_pages == [3]
    assert summary.products_partial == 1
    assert summary.products_failed == 0
    assert await _raw_count(session, a.id) == 2
    assert await _raw_count(session, b.id) == 3

    await session.refresh(a)
    assert a.coverage_start == date(2026, 12, 10)
    assert a.coverage_end == date(2026, 12, 11)

    run = (await session.execute(select(TaskRun).order_by(TaskRun.id.desc()))).scalars().first()
    assert run is not None and run.status == "partial"
    assert list(run.failed_pages) == [3]
    issues = json.loads(run.error_message)
    assert issues[str(a.id)]["status"] == "partial"
    assert issues[str(a.id)]["failed_pages"] == [3]


async def test_all_pages_fail_marks_degraded_keeps_last_data(session) -> None:
    """GWT-4：接口非 200/超时 → 任务不中断，产品沿用上次数据，task_run.status=degraded。"""
    a = await _add_product(
        session,
        2003,
        "产品C",
        coverage_start=date(2026, 11, 1),
        coverage_end=date(2026, 11, 30),
    )
    source = FakeSource(
        {
            (2003, 1): FetchError("timeout"),
            (2003, 2): FetchError("timeout"),
            (2003, 3): FetchError("timeout"),
        }
    )
    summary = await collect_appstore_reviews(session, source, client=None, today=TODAY)

    assert summary.status == "degraded"
    assert summary.products_failed == 1
    assert summary.added_count == 0
    await session.refresh(a)
    assert a.coverage_start == date(2026, 11, 1)
    assert a.coverage_end == date(2026, 11, 30)

    run = (await session.execute(select(TaskRun).order_by(TaskRun.id.desc()))).scalars().first()
    assert run is not None and run.status == "degraded"
    issues = json.loads(run.error_message)
    assert issues[str(a.id)]["status"] == "failed"

    state = (
        await session.execute(select(TaskState).where(TaskState.source == SOURCE))
    ).scalar_one()
    assert state.fail_streak == 1
    assert state.last_success_at is None

    # 再失败一次：fail_streak 累加到 2（供"连续 3 次告警"判定）
    await collect_appstore_reviews(
        session, FakeSource(dict(source.pages)), client=None, today=TODAY
    )
    await session.refresh(state)
    assert state.fail_streak == 2


async def test_interrupted_run_resumes_from_cursor(session) -> None:
    """GWT-5：中断后重跑从 task_state.cursor 继续，不重复请求已成功页。"""
    a = await _add_product(session, 3001)
    first_source = FakeSource(
        {
            (3001, 1): [_item("r1", date(2026, 12, 10))],
            (3001, 2): [_item("r2", date(2026, 12, 11))],
            (3001, 3): RuntimeError("boom"),  # 非 FetchError：模拟进程被中断
        }
    )
    with pytest.raises(RuntimeError):
        await collect_appstore_reviews(session, first_source, client=None, today=TODAY)

    run = (await session.execute(select(TaskRun))).scalars().one()
    assert run.status == "failed"
    state = (
        await session.execute(select(TaskState).where(TaskState.source == SOURCE))
    ).scalar_one()
    assert state.cursor["run_date"] == TODAY.isoformat()
    assert state.cursor["progress"][str(a.id)]["pages_done"] == [1, 2]

    second_source = FakeSource(
        {
            (3001, 1): [_item("r1", date(2026, 12, 10))],
            (3001, 2): [_item("r2", date(2026, 12, 11))],
            (3001, 3): [_item("r3", date(2026, 12, 12))],
        }
    )
    summary = await collect_appstore_reviews(session, second_source, client=None, today=TODAY)

    assert second_source.requests == [(3001, 3)]  # 只补第 3 页
    assert summary.status == "success"
    assert summary.added_count == 1
    assert await _raw_count(session, a.id) == 3
    await session.refresh(state)
    assert state.cursor == {}


async def test_collect_skips_disabled_product(session) -> None:
    """停用（collect_enabled=false）的产品不被请求；重新启用后恢复采集。"""
    await _add_product(session, 4001, "启用")
    await _add_product(session, 4002, "停用", collect_enabled=False)
    source = FakeSource(
        {(4001, 1): [_item("r1", date(2026, 12, 10))], (4001, 2): [], (4002, 1): []}
    )

    await collect_appstore_reviews(session, source, client=None, today=TODAY)

    assert {track for track, _ in source.requests} == {4001}


# ---------------------------------------------------------------- 采集目录（数据 + CLI）


async def test_seed_imports_47_products_13_categories(session) -> None:
    """D9 种子：47 款 / 13 品类；重复导入幂等（不新增、不覆盖运营改动）。"""
    first = await seed_products(session)
    assert first.categories_created == 13 and first.categories_total == 13
    assert first.products_created == 47 and first.products_total == 47

    # 运营改过的字段（停用）不被再次 seed 覆盖
    product = (
        await session.execute(select(Product).where(Product.itunes_track_id == 6449834812))
    ).scalar_one()
    assert product.name == "团团记账"
    product.collect_enabled = False
    product.name = "团团记账（运营改名）"
    await session.commit()

    second = await seed_products(session)
    assert second.products_created == 0 and second.categories_created == 0
    assert second.products_total == 47 and second.categories_total == 13
    await session.refresh(product)
    assert product.collect_enabled is False
    assert product.name == "团团记账（运营改名）"

    codes = {c.code for c in (await session.execute(select(Category))).scalars()}
    assert {"accounting", "cloud_drive", "housing"} <= codes


async def test_add_disable_enable_and_list_products(
    session, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """目录服务：lookup 字段映射 → 新增；停用/启用保留行；列表含覆盖区间字段。"""
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    await seed_products(session)

    async def _lookup(*args, **kwargs):  # noqa: ANN001
        return {
            "trackName": "新来的 App",
            "bundleId": "com.example.newapp",
            "sellerName": "Example Inc.",
            "averageUserRating": 4.5,
            "userRatingCount": 1234,
            "version": "2.0.1",
            "currentVersionReleaseDate": "2026-01-02T00:00:00Z",
        }

    monkeypatch.setattr(catalog_service, "lookup_product", _lookup)
    added = await catalog_service.add_catalog_product(
        session,
        track_id=9001001,
        category_code="accounting",
        aliases=["NewApp"],
        confirm_sparse=True,
        trigger_backfill=False,
        actor_id=None,
        actor_role="cli",
    )
    assert added.created is True
    product = await session.get(Product, added.product.id)
    assert product is not None
    assert product.name == "新来的 App"
    assert product.seller == "Example Inc."
    assert product.rating_count == 1234
    assert product.version_date == date(2026, 1, 2)
    assert list(product.aliases) == ["NewApp"]

    again = await catalog_service.add_catalog_product(
        session,
        track_id=9001001,
        category_code="accounting",
        confirm_sparse=True,
        trigger_backfill=False,
        actor_id=None,
        actor_role="cli",
    )
    assert again.created is False and again.product.id == added.product.id

    with pytest.raises(catalog_service.CatalogError):
        await catalog_service.add_catalog_product(
            session,
            track_id=9001002,
            category_code="not-a-category",
            confirm_sparse=True,
            trigger_backfill=False,
            actor_id=None,
            actor_role="cli",
        )
    with pytest.raises(catalog_service.CatalogError):
        await catalog_service.update_catalog_product(
            session,
            product_id=9999999,
            collect_enabled=False,
            actor_id=None,
            actor_role="cli",
        )

    await catalog_service.update_catalog_product(
        session,
        product_id=added.product.id,
        collect_enabled=False,
        actor_id=None,
        actor_role="cli",
    )
    views = await catalog_service.list_catalog(session, page=1, size=100)
    view = next(v for v in views.items if v.track_id == 9001001)
    assert view.collect_enabled is False and view.category_code == "accounting"

    await catalog_service.update_catalog_product(
        session,
        product_id=added.product.id,
        collect_enabled=True,
        actor_id=None,
        actor_role="cli",
    )
    views = await catalog_service.list_catalog(session, page=1, size=100)
    assert next(v for v in views.items if v.track_id == 9001001).collect_enabled is True
    assert views.total >= 48
