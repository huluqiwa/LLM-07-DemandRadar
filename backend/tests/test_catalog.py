"""DR-047 采集目录：服务/API/补采真库与业务场景测试。"""

from __future__ import annotations

import asyncio
from argparse import Namespace
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import cli
from app import db as app_db
from app import main as main_module
from app.audit import read_audit_events
from app.auth_tokens import create_access_token
from app.collector.base import PageResult, RawReviewItem
from app.config import get_settings
from app.main import app
from app.models.catalog import Category, Evidence, Product, RawReview
from app.models.tasks import TaskRun, TaskState
from app.models.users import AppUser
from app.schemas.catalog_admin import CatalogAddResponse, CatalogProductItem
from app.services import catalog as catalog_service
from app.services import collection as collection_service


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
    catalog_service.reset_catalog_caches()
    engine = create_async_engine(migrated_db)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield session, factory, tmp_path
    finally:
        await engine.dispose()
        catalog_service.reset_catalog_caches()
        await _truncate(migrated_db)


async def _seed(session: AsyncSession) -> tuple[int, int]:
    cat = Category(code="tools", name="工具", is_active=True)
    cat2 = Category(code="finance", name="理财", is_active=True, sort_order=2)
    session.add_all([cat, cat2])
    await session.commit()
    user = AppUser(email="admin@example.com", password_hash="x", role="admin", is_active=True)
    session.add(user)
    await session.commit()
    return int(cat.id), int(user.id)


def _lookup_payload(track_id: int) -> dict[str, Any]:
    return {
        "trackId": track_id,
        "trackName": f"网盘-{track_id}",
        "sellerName": "测试卖家",
        "averageUserRating": 4.3,
        "userRatingCount": 1200,
        "bundleId": f"com.example.{track_id}",
    }


def _review(day: date) -> RawReviewItem:
    return RawReviewItem(
        source_ref=f"r-{day.isoformat()}",
        payload={"id": {"label": f"r-{day.isoformat()}"}},
        review_date=day,
    )


class _FakeReviewSource:
    source = "appstore_review"
    max_pages = 2
    request_interval_seconds = 0.0

    def __init__(self, day: date) -> None:
        self.day = day

    async def fetch_page(self, client: Any, product: Product, page: int) -> PageResult:
        return PageResult(
            page=page,
            items=[_review(self.day - timedelta(days=page - 1))] if page == 1 else [],
        )


async def _fake_probe(self: Any, client: Any, track_id: int, page: int = 1) -> PageResult:
    today = date.today()
    return PageResult(page=page, items=[_review(today - timedelta(days=i)) for i in range(6)])


async def test_search_existing_and_new_candidates(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """搜索补齐库内样本与外部探针样本。"""
    session, _factory, _tmp = env
    await _seed(session)
    existing = Product(
        itunes_track_id=111,
        name="已在库",
        coverage_start=date(2026, 12, 1),
        coverage_end=date(2026, 12, 20),
    )
    session.add(existing)
    await session.commit()

    async def _search(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "track_id": 111,
                "name": "已在库",
                "seller": None,
                "bundle_id": None,
                "avg_rating": 4.1,
                "rating_count": 10,
                "artwork_url": None,
            },
            {
                "track_id": 222,
                "name": "新候选",
                "seller": "卖家",
                "bundle_id": "b",
                "avg_rating": 4.2,
                "rating_count": 20,
                "artwork_url": None,
            },
        ]

    monkeypatch.setattr(catalog_service, "search_apps", _search)
    monkeypatch.setattr(catalog_service.AppStoreReviewSource, "fetch_track_page", _fake_probe)
    response = await catalog_service.search_catalog(session, " 网盘 ")
    assert len(response.items) == 2
    assert response.items[0].already_added_product_id == int(existing.id)
    assert response.items[0].sample is not None and response.items[0].sample.source == "db"
    assert response.items[1].sample is not None
    assert response.items[1].sample.reviews_30d == 6


async def test_add_duplicate_sparse_and_audit(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """稀疏 409 → 确认加入 → 重复返回已存在；审计落盘。"""
    session, _factory, _tmp = env
    _cat_id, user_id = await _seed(session)

    async def _lookup(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _lookup_payload(333)

    monkeypatch.setattr(catalog_service, "lookup_product", _lookup)
    monkeypatch.setattr(catalog_service.AppStoreReviewSource, "fetch_track_page", _fake_probe)

    with pytest.raises(catalog_service.CatalogError) as exc:
        await catalog_service.add_catalog_product(
            session, track_id=333, category_code="tools", actor_id=user_id, actor_role="admin"
        )
    assert exc.value.code == "sparse_sample"

    result = await catalog_service.add_catalog_product(
        session,
        track_id=333,
        category_code="tools",
        aliases=["网盘甲", "网盘甲"],
        confirm_sparse=True,
        actor_id=user_id,
        actor_role="admin",
    )
    assert result.created is True
    assert result.product.category_code == "tools"
    assert result.backfill_task_id is not None
    task = await session.get(TaskRun, result.backfill_task_id)
    assert task is not None and task.task_name == "catalog_backfill"
    assert task.source == "admin_catalog"

    duplicate = await catalog_service.add_catalog_product(
        session,
        track_id=333,
        category_code="tools",
        confirm_sparse=True,
        actor_id=user_id,
        actor_role="admin",
    )
    assert duplicate.created is False
    assert duplicate.product.id == result.product.id
    count = (await session.execute(select(func.count(Product.id)))).scalar_one()
    assert count == 1
    assert any(event["event"] == "catalog_product_added" for event in read_audit_events())


async def test_update_category_disable_and_enable(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改品类/停用/启用写回产品并各写审计。"""
    session, _factory, _tmp = env
    _cat_id, user_id = await _seed(session)

    async def _lookup(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _lookup_payload(444)

    monkeypatch.setattr(catalog_service, "lookup_product", _lookup)
    monkeypatch.setattr(catalog_service.AppStoreReviewSource, "fetch_track_page", _fake_probe)
    added = await catalog_service.add_catalog_product(
        session,
        track_id=444,
        category_code="tools",
        confirm_sparse=True,
        trigger_backfill=False,
        actor_id=user_id,
        actor_role="admin",
    )
    updated = await catalog_service.update_catalog_product(
        session,
        product_id=added.product.id,
        category_code="finance",
        collect_enabled=False,
        note="暂停观察",
        note_provided=True,
        actor_id=user_id,
        actor_role="admin",
    )
    assert updated.category_code == "finance"
    assert updated.collect_enabled is False
    product = await session.get(Product, added.product.id)
    assert product is not None and product.collect_enabled is False
    events = [event["event"] for event in read_audit_events()]
    assert "catalog_category_changed" in events
    assert "catalog_product_disabled" in events

    enabled = await catalog_service.update_catalog_product(
        session,
        product_id=added.product.id,
        collect_enabled=True,
        actor_id=user_id,
        actor_role="admin",
    )
    assert enabled.collect_enabled is True
    assert "catalog_product_enabled" in [event["event"] for event in read_audit_events()]


async def test_standalone_collection_does_not_touch_global_state(env: Any) -> None:
    """standalone 采集不写全局 task_state 游标，只写本产品 raw/覆盖。"""
    session, _factory, _tmp = env
    await _seed(session)
    product = Product(itunes_track_id=555, name="单独产品")
    session.add(product)
    await session.commit()
    source = _FakeReviewSource(date(2026, 12, 20))
    summary = await collection_service.collect_appstore_reviews(
        session,
        source,  # type: ignore[arg-type]
        client=object(),
        only_track_ids=[555],
        standalone=True,
        task_source="admin_catalog",
    )
    assert summary.status == "success"
    assert summary.added_count == 1
    task = await session.get(TaskRun, summary.task_run_id)
    assert task is not None and task.task_name == "catalog_backfill"
    assert task.source == "admin_catalog"
    assert (await session.execute(select(func.count(TaskState.source)))).scalar_one() == 0
    assert (await session.execute(select(func.count(RawReview.id)))).scalar_one() == 1


async def test_backfill_marks_product_success(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """补采成功更新产品状态与最近成功时间（采集/归一化 mock）。"""
    session, factory, _tmp = env
    await _seed(session)
    product = Product(itunes_track_id=666, name="补采产品", last_collect_status="pending")
    session.add(product)
    await session.commit()
    task = TaskRun(task_name="catalog_backfill", source="admin_catalog", status="running")
    session.add(task)
    await session.commit()
    task_id, product_id = int(task.id), int(product.id)

    async def _collect(*args: Any, **kwargs: Any) -> collection_service.RunSummary:
        return collection_service.RunSummary(
            task_run_id=task_id,
            status="success",
            run_date=date.today(),
            added_count=1,
            raw_ids=[1],
            products_total=1,
        )

    async def _normalize(*args: Any, **kwargs: Any) -> Any:
        return object()

    monkeypatch.setattr(catalog_service, "get_session_factory", lambda: factory)
    monkeypatch.setattr(catalog_service.collection_service, "collect_appstore_reviews", _collect)
    monkeypatch.setattr(catalog_service.evidence_service, "normalize_raw_ids", _normalize)
    await catalog_service.run_catalog_backfill(product_id, task_id)
    async with factory() as check:
        fresh = await check.get(Product, product_id)
        assert fresh is not None
        assert fresh.last_collect_status == "success"
        assert fresh.last_collected_at is not None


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


def _auth(user_id: int, role: str = "admin") -> dict[str, str]:
    token = create_access_token(
        user_id, role, secret=get_settings().jwt_secret, expires_minutes=120
    )
    return {"cookie": f"dr_access={token}"}


async def test_api_permissions_and_search(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """游客 401、普通用户 403、管理员可搜索。"""
    session, factory, _tmp = env
    _cat_id, admin_id = await _seed(session)
    normal = AppUser(email="normal@example.com", password_hash="x", role="user", is_active=True)
    session.add(normal)
    await session.commit()
    normal_id = int(normal.id)

    async def _search(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(catalog_service, "search_apps", _search)
    async with _client(session, factory) as client:
        assert (await client.get("/api/admin/catalog/search?q=网盘")).status_code == 401
        assert (
            await client.get("/api/admin/catalog/search?q=网盘", headers=_auth(normal_id, "user"))
        ).status_code == 403
        resp = await client.get("/api/admin/catalog/search?q=网盘", headers=_auth(admin_id))
        assert resp.status_code == 200
        assert resp.json()["items"] == []


async def test_disabled_product_not_collected(env: Any) -> None:
    """GWT-3：停用产品不再被采集器选中。"""
    session, _factory, _tmp = env
    await _seed(session)
    product = Product(
        itunes_track_id=777,
        name="禁用产品",
        collect_enabled=False,
    )
    session.add(product)
    await session.commit()
    source = _FakeReviewSource(date(2026, 12, 20))
    summary = await collection_service.collect_appstore_reviews(
        session,
        source,  # type: ignore[arg-type]
        client=object(),
        only_track_ids=[777],
        standalone=True,
    )
    assert summary.products_total == 0
    assert (await session.execute(select(func.count(RawReview.id)))).scalar_one() == 0


async def test_api_add_returns_created_and_duplicate(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST 接口：新建 201、重复 200，并调度补采但不执行真实任务。"""
    session, factory, _tmp = env
    _cat_id, admin_id = await _seed(session)
    item = CatalogProductItem(
        id=1000,
        track_id=123,
        name="接口候选",
        category_code="tools",
        category_name="工具",
        collect_enabled=True,
        is_active=True,
        last_collect_status="pending",
    )

    async def _add(*args: Any, **kwargs: Any) -> CatalogAddResponse:
        created = kwargs.get("track_id") == 123
        return CatalogAddResponse(
            created=created,
            product=item,
            backfill_task_id=77 if created else None,
        )

    async def _noop(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(catalog_service, "add_catalog_product", _add)
    monkeypatch.setattr(catalog_service, "run_catalog_backfill", _noop)
    async with _client(session, factory) as client:
        body = {"track_id": 123, "category_code": "tools", "confirm_sparse": True}
        first = await client.post("/api/admin/catalog", json=body, headers=_auth(admin_id))
        assert first.status_code == 201
        assert first.json()["created"] is True
        second = await client.post(
            "/api/admin/catalog",
            json={"track_id": 456, "category_code": "tools", "confirm_sparse": True},
            headers=_auth(admin_id),
        )
        assert second.status_code == 200
        assert second.json()["created"] is False


async def test_cli_add_uses_catalog_service(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI products add 与后台共用目录 service，角色为 cli。"""
    session, factory, _tmp = env
    _cat_id, _admin_id = await _seed(session)
    item = CatalogProductItem(
        id=2000,
        track_id=888,
        name="CLI候选",
        category_code="tools",
        category_name="工具",
        collect_enabled=True,
        is_active=True,
        last_collect_status="never",
    )
    calls: dict[str, Any] = {}

    async def _add(*args: Any, **kwargs: Any) -> CatalogAddResponse:
        calls.update(kwargs)
        return CatalogAddResponse(created=True, product=item, backfill_task_id=None)

    monkeypatch.setattr(catalog_service, "add_catalog_product", _add)
    monkeypatch.setattr(cli, "get_session_factory", lambda: factory)
    code = await cli._cmd_products(
        Namespace(
            products_command="add",
            track_id=888,
            category="tools",
            alias=[],
            note=None,
            confirm_sparse=True,
            no_backfill=True,
        )
    )
    assert code == 0
    assert calls["actor_role"] == "cli"
    assert calls["trigger_backfill"] is False


class _CatalogReviewSource:
    source = "appstore_review"
    max_pages = 2
    request_interval_seconds = 0.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def fetch_page(self, client: Any, product: Product, page: int) -> PageResult:
        if page != 1:
            return PageResult(page=page, items=[])
        payload = {
            "id": {"label": "catalog-chain-1"},
            "updated": {"label": "2026-12-20T08:00:00-07:00"},
            "content": {"label": "界面太复杂了"},
            "im:rating": {"label": "1"},
            "im:version": {"label": "1.0"},
            "author": {"name": {"label": "tester"}},
        }
        return PageResult(
            page=1,
            items=[
                RawReviewItem(
                    source_ref="catalog-chain-1", payload=payload, review_date=date(2026, 12, 20)
                )
            ],
        )


async def test_add_then_backfill_creates_evidence_and_status(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GWT-1 全链路：收录 → 单产品采集 → 定向归一化 → 成功/证据/覆盖/task.source。"""
    session, factory, _tmp = env
    await _seed(session)

    async def _lookup(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _lookup_payload(999)

    monkeypatch.setattr(catalog_service, "lookup_product", _lookup)
    monkeypatch.setattr(catalog_service, "AppStoreReviewSource", _CatalogReviewSource)
    monkeypatch.setattr(catalog_service, "get_session_factory", lambda: factory)
    added = await catalog_service.add_catalog_product(
        session,
        track_id=999,
        category_code="tools",
        confirm_sparse=True,
        actor_id=None,
        actor_role="cli",
    )
    assert added.created is True
    assert added.backfill_task_id is not None
    await catalog_service.run_catalog_backfill(added.product.id, added.backfill_task_id)
    async with factory() as check:
        product = await check.get(Product, added.product.id)
        assert product is not None
        assert product.last_collect_status == "success"
        assert product.last_collected_at is not None
        assert product.coverage_end == date(2026, 12, 20)
        assert (await check.execute(select(func.count(RawReview.id)))).scalar_one() == 1
        assert (await check.execute(select(func.count(Evidence.id)))).scalar_one() == 1
        task = await check.get(TaskRun, added.backfill_task_id)
        assert task is not None and task.source == "admin_catalog"


async def test_concurrent_backfill_start_only_one(env: Any) -> None:
    """并发重试补采同一产品时，advisory lock 只允许一个成功。"""
    session, factory, _tmp = env
    await _seed(session)
    product = Product(
        itunes_track_id=888001,
        name="并发补采",
        last_collect_status="success",
    )
    session.add(product)
    await session.commit()
    product_id = int(product.id)

    async def _start() -> int | str:
        async with factory() as other:
            try:
                return await catalog_service.start_catalog_backfill(
                    other, product_id=product_id, actor_id=None, actor_role="cli"
                )
            except catalog_service.CatalogError as exc:
                return exc.code

    first, second = await asyncio.gather(_start(), _start())
    codes = sorted([first, second], key=str)
    assert any(isinstance(value, int) for value in codes)
    assert any(value == "backfill_in_progress" for value in codes)


async def test_concurrent_add_same_track_only_one_row(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两个 session 同时收录同一 trackId：一个新建，另一个返回已存在。"""
    session, factory, _tmp = env
    _cat_id, _user_id = await _seed(session)

    async def _lookup(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return _lookup_payload(888002)

    monkeypatch.setattr(catalog_service, "lookup_product", _lookup)

    async def _add() -> bool:
        async with factory() as other:
            result = await catalog_service.add_catalog_product(
                other,
                track_id=888002,
                category_code="tools",
                confirm_sparse=True,
                trigger_backfill=False,
                actor_id=None,
                actor_role="cli",
            )
            return result.created

    results = await asyncio.gather(_add(), _add())
    assert sorted(results) == [False, True]
    async with factory() as check:
        count = (
            await check.execute(
                select(func.count(Product.id)).where(Product.itunes_track_id == 888002)
            )
        ).scalar_one()
        assert count == 1
