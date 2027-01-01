"""DR-047 采集目录后台服务：搜索、收录、启停、改品类与单产品补采。

唯一入口约定：后台 API 与 CLI 的目录变更都调用本模块；搜索只读、不写库。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.auth_config import get_auth_config
from app.catalog_config import CatalogConfig, get_catalog_config
from app.collector.appstore import AppStoreReviewSource, lookup_product, search_apps
from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.config import get_settings
from app.db import get_session_factory
from app.models.catalog import Category, Evidence, Product
from app.models.tasks import TaskRun
from app.schemas.catalog_admin import (
    CatalogAddResponse,
    CatalogCategoryItem,
    CatalogListResponse,
    CatalogProductItem,
    CatalogSample,
    CatalogSearchItem,
    CatalogSearchResponse,
)
from app.services import collection as collection_service
from app.services import evidence as evidence_service
from app.services.products import product_fields_from_lookup

logger = logging.getLogger(__name__)

CATALOG_BACKFILL_TASK = "catalog_backfill"
CATALOG_BACKFILL_SOURCE = "admin_catalog"
_SAMPLE_PAGE_SIZE = 50
_SEARCH_CACHE: dict[str, tuple[float, CatalogSearchResponse]] = {}
_PROBE_CACHE: dict[int, tuple[float, CatalogSample | None, str | None]] = {}
_MAX_CACHE = 256


class CatalogError(Exception):
    """采集目录业务错误（由路由转统一错误体）。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


def reset_catalog_caches() -> None:
    """测试用：清空进程内搜索/探针缓存。"""
    _SEARCH_CACHE.clear()
    _PROBE_CACHE.clear()


def _today() -> date:
    """业务时区今天。"""
    return datetime.now(ZoneInfo(get_settings().tz)).date()


def _cache_get(key: str, ttl: int) -> CatalogSearchResponse | None:
    """读取带 TTL 的搜索缓存；过期项直接移除。"""
    entry = _SEARCH_CACHE.get(key)
    if entry is None:
        return None
    saved_at, value = entry
    if ttl <= 0 or time.monotonic() - saved_at > ttl:
        _SEARCH_CACHE.pop(key, None)
        return None
    return value


def _probe_cache_get(track_id: int, ttl: int) -> tuple[CatalogSample | None, str | None] | None:
    """读取每个 trackId 的探针缓存；过期项直接移除。"""
    entry = _PROBE_CACHE.get(track_id)
    if entry is None:
        return None
    saved_at, sample, error = entry
    if ttl <= 0 or time.monotonic() - saved_at > ttl:
        _PROBE_CACHE.pop(track_id, None)
        return None
    return sample, error


def _clean_query(query: str, cfg: CatalogConfig) -> str:
    """规范化搜索词：拒绝空白、超长与控制字符。"""
    if any(ord(ch) < 32 for ch in query):
        raise CatalogError(422, "invalid_query", "搜索词包含非法控制字符")
    text = " ".join(query.split())
    if not text or len(text) > cfg.query_max_chars:
        raise CatalogError(422, "invalid_query", f"搜索词长度需为 1–{cfg.query_max_chars}")
    return text


def _sample_from_items(items: list[object], *, since: date) -> CatalogSample:
    dates = [item.review_date for item in items if hasattr(item, "review_date")]
    in_window = [day for day in dates if day >= since]
    capped = len(items) >= _SAMPLE_PAGE_SIZE and len(in_window) == len(items)
    return CatalogSample(
        reviews_30d=_SAMPLE_PAGE_SIZE if capped else len(in_window),
        capped=capped,
        coverage_start=min(dates) if dates else None,
        coverage_end=max(dates) if dates else None,
        source="rss_page1",
    )


async def _probe_sample(
    source: AppStoreReviewSource,
    client: httpx.AsyncClient,
    track_id: int,
    cfg: CatalogConfig,
) -> tuple[CatalogSample | None, str | None]:
    """抓评论第 1 页估算近 30 日样本；失败返回 (None, 短错误码)。"""
    cached = _probe_cache_get(track_id, cfg.probe_cache_ttl_seconds)
    if cached is not None:
        return cached
    since = _today() - timedelta(days=cfg.sample_window_days)
    sample: CatalogSample | None
    error: str | None
    try:
        page = await source.fetch_track_page(client, track_id, 1)
    except FetchError as exc:
        if "empty review feed" in str(exc):
            # 首页空 feed：Apple 对“无评论/限流”都返回 200 空 feed；按 0 条样本提示运营确认。
            sample, error = CatalogSample(reviews_30d=0, source="rss_page1"), None
        else:
            sample, error = None, "sample_unavailable"
    except Exception as exc:  # noqa: BLE001 - 探针失败不能拖垮搜索
        logger.warning("catalog probe failed track_id=%s err=%s", track_id, type(exc).__name__)
        sample, error = None, "sample_unavailable"
    else:
        sample, error = _sample_from_items(list(page.items), since=since), None
    if len(_PROBE_CACHE) >= _MAX_CACHE * 2:
        _PROBE_CACHE.pop(next(iter(_PROBE_CACHE)))
    _PROBE_CACHE[track_id] = (time.monotonic(), sample, error)
    return sample, error


async def _db_sample(session: AsyncSession, product: Product, cfg: CatalogConfig) -> CatalogSample:
    since = _today() - timedelta(days=cfg.sample_window_days)
    count = int(
        (
            await session.execute(
                select(func.count(Evidence.id)).where(
                    Evidence.product_id == product.id,
                    Evidence.env == "live",
                    Evidence.review_date >= since,
                )
            )
        ).scalar_one()
        or 0
    )
    return CatalogSample(
        reviews_30d=count,
        capped=False,
        coverage_start=product.coverage_start,
        coverage_end=product.coverage_end,
        source="db",
    )


async def search_catalog(
    session: AsyncSession,
    query: str,
    *,
    client: httpx.AsyncClient | None = None,
    config: CatalogConfig | None = None,
) -> CatalogSearchResponse:
    """搜索 App Store 候选并补充库内状态/样本；外部搜索失败返回空列表 + error。"""
    cfg = config or get_catalog_config()
    text = _clean_query(query, cfg)
    settings = get_collector_config().appstore
    cache_key = f"{settings.country}:{text.casefold()}"
    cached = _cache_get(cache_key, cfg.search_cache_ttl_seconds)
    if cached is not None:
        return cached

    own_client = client is None
    active = client or httpx.AsyncClient(timeout=settings.request_timeout_seconds)
    try:
        started = time.monotonic()
        try:
            raw_items = await asyncio.wait_for(
                search_apps(active, text, settings, limit=cfg.search_limit),
                timeout=cfg.search_timeout_seconds,
            )
        except TimeoutError:
            logger.warning("catalog search timed out")
            return CatalogSearchResponse(items=[], error="search_unavailable")
        except FetchError as exc:
            logger.warning("catalog search failed: %s", exc)
            return CatalogSearchResponse(items=[], error="search_unavailable")

        track_ids = [int(item["track_id"]) for item in raw_items]
        existing_rows: list[Product] = []
        if track_ids:
            existing_rows = list(
                (
                    await session.execute(
                        select(Product).where(Product.itunes_track_id.in_(track_ids))
                    )
                ).scalars()
            )
        existing = {int(row.itunes_track_id): row for row in existing_rows}

        source = AppStoreReviewSource(settings, tz_name=get_settings().tz)
        semaphore = asyncio.Semaphore(cfg.probe_concurrency)

        async def probe(track_id: int) -> tuple[CatalogSample | None, str | None]:
            async with semaphore:
                try:
                    return await asyncio.wait_for(
                        _probe_sample(source, active, track_id, cfg),
                        timeout=cfg.probe_timeout_seconds,
                    )
                except TimeoutError:
                    return None, "sample_unavailable"

        new_ids = [track_id for track_id in track_ids if track_id not in existing]
        remaining = cfg.search_timeout_seconds - (time.monotonic() - started)
        probes: list[tuple[CatalogSample | None, str | None]]
        if remaining <= 0:
            probes = [(None, "sample_unavailable") for _ in new_ids]
        else:
            try:
                probes = await asyncio.wait_for(
                    asyncio.gather(*(probe(track_id) for track_id in new_ids)),
                    timeout=remaining,
                )
            except TimeoutError:
                probes = [(None, "sample_unavailable") for _ in new_ids]
        probe_map = dict(zip(new_ids, probes, strict=True))

        items: list[CatalogSearchItem] = []
        for raw in raw_items:
            track_id = int(raw["track_id"])
            product = existing.get(track_id)
            sample: CatalogSample | None
            error: str | None
            if product is not None:
                sample = await _db_sample(session, product, cfg)
                error = None
            else:
                sample, error = probe_map[track_id]
            items.append(
                CatalogSearchItem(
                    track_id=track_id,
                    name=str(raw["name"]),
                    seller=raw.get("seller"),
                    bundle_id=raw.get("bundle_id"),
                    avg_rating=raw.get("avg_rating"),
                    rating_count=raw.get("rating_count"),
                    artwork_url=raw.get("artwork_url"),
                    already_added_product_id=int(product.id) if product is not None else None,
                    collect_enabled=bool(product.collect_enabled) if product is not None else None,
                    sample=sample,
                    sample_error=error,
                )
            )
        response = CatalogSearchResponse(items=items)
        if len(_SEARCH_CACHE) >= _MAX_CACHE:
            _SEARCH_CACHE.pop(next(iter(_SEARCH_CACHE)))
        _SEARCH_CACHE[cache_key] = (time.monotonic(), response)
        return response
    finally:
        if own_client:
            await active.aclose()


async def list_categories(session: AsyncSession) -> list[CatalogCategoryItem]:
    """返回品类下拉项（含停用标记）。"""
    rows = (
        (await session.execute(select(Category).order_by(Category.sort_order, Category.id)))
        .scalars()
        .all()
    )
    return [
        CatalogCategoryItem(code=row.code, name=row.name, is_active=bool(row.is_active))
        for row in rows
    ]


def _to_item(
    product: Product, category_code: str | None = None, category_name: str | None = None
) -> CatalogProductItem:
    """ORM 产品转接口行。"""
    return CatalogProductItem(
        id=int(product.id),
        track_id=int(product.itunes_track_id),
        name=product.name,
        category_code=category_code,
        category_name=category_name,
        collect_enabled=bool(product.collect_enabled),
        is_active=bool(product.is_active),
        avg_rating=float(product.avg_rating) if product.avg_rating is not None else None,
        rating_count=product.rating_count,
        coverage_start=product.coverage_start,
        coverage_end=product.coverage_end,
        last_collected_at=product.last_collected_at,
        last_collect_status=product.last_collect_status,
        last_collect_error=product.last_collect_error,
    )


async def list_catalog(
    session: AsyncSession,
    *,
    query: str | None = None,
    status: str | None = None,
    category_code: str | None = None,
    page: int = 1,
    size: int | None = None,
    config: CatalogConfig | None = None,
) -> CatalogListResponse:
    """分页查询目录产品；status 支持 enabled/disabled 或采集状态值。"""
    cfg = config or get_catalog_config()
    page = max(1, page)
    page_size = min(max(1, size or cfg.list_page_size), cfg.list_max_page_size)
    conditions = []
    if query:
        text = " ".join(query.split())
        if text:
            escaped = text.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_")
            like = f"%{escaped}%"
            conditions.append(
                or_(
                    Product.name.ilike(like, escape="\\"),
                    Product.bundle_id.ilike(like, escape="\\"),
                )
            )
    if category_code:
        category_id = select(Category.id).where(Category.code == category_code).scalar_subquery()
        conditions.append(Product.category_id == category_id)
    if status == "enabled":
        conditions.append(Product.collect_enabled.is_(True))
    elif status == "disabled":
        conditions.append(Product.collect_enabled.is_(False))
    elif status:
        conditions.append(Product.last_collect_status == status)

    base = select(Product, Category.code, Category.name).outerjoin(
        Category, Category.id == Product.category_id
    )
    count_stmt = select(func.count(Product.id)).outerjoin(
        Category, Category.id == Product.category_id
    )
    if conditions:
        base = base.where(*conditions)
        count_stmt = count_stmt.where(*conditions)
    total = int((await session.execute(count_stmt)).scalar_one() or 0)
    rows = (
        await session.execute(
            base.order_by(Product.id).offset((page - 1) * page_size).limit(page_size)
        )
    ).all()
    items = [_to_item(product, code, category_name) for product, code, category_name in rows]
    total_pages = max(1, (total + page_size - 1) // page_size)
    return CatalogListResponse(
        items=items, page=page, size=page_size, total=total, total_pages=total_pages
    )


async def _category(session: AsyncSession, code: str) -> Category:
    row = (
        await session.execute(select(Category).where(Category.code == code))
    ).scalar_one_or_none()
    if row is None:
        raise CatalogError(422, "unknown_category", f"未知品类: {code}")
    if not row.is_active:
        raise CatalogError(422, "inactive_category", f"品类已停用: {code}")
    return row


async def product_by_track(session: AsyncSession, track_id: int) -> Product:
    """按 trackId 取目录产品；不存在抛 404。"""
    product = await _existing_by_track(session, track_id)
    if product is None:
        raise CatalogError(404, "product_not_found", "产品不存在")
    return product


async def _existing_by_track(session: AsyncSession, track_id: int) -> Product | None:
    return (
        await session.execute(select(Product).where(Product.itunes_track_id == track_id))
    ).scalar_one_or_none()


async def catalog_item(session: AsyncSession, product: Product) -> CatalogProductItem:
    """公开适配器：产品 ORM 转后台接口行（CLI 复用）。"""
    return await _item(session, product)


async def _item(session: AsyncSession, product: Product) -> CatalogProductItem:
    row = (
        await session.execute(
            select(Category.code, Category.name).where(Category.id == product.category_id)
        )
    ).first()
    return _to_item(product, row[0] if row else None, row[1] if row else None)


def _normalize_aliases(aliases: list[str], cfg: CatalogConfig) -> list[str]:
    result: list[str] = []
    for value in aliases:
        text = str(value).strip()
        if not text:
            continue
        if len(text) > cfg.alias_max_chars:
            raise CatalogError(422, "invalid_alias", f"别名最长 {cfg.alias_max_chars} 字")
        if text not in result:
            result.append(text)
    if len(result) > cfg.alias_max_count:
        raise CatalogError(422, "invalid_alias", f"别名最多 {cfg.alias_max_count} 个")
    return result


async def _create_backfill_task(
    session: AsyncSession, product: Product, *, commit: bool = True
) -> int:
    run = TaskRun(
        task_name=CATALOG_BACKFILL_TASK,
        source=CATALOG_BACKFILL_SOURCE,
        status="running",
        trace_id=f"catalog:{product.id}",
        error_message=json.dumps(
            {"product_id": int(product.id), "track_id": int(product.itunes_track_id)},
            ensure_ascii=False,
        ),
    )
    session.add(run)
    await session.flush()
    task_id = int(run.id)
    if commit:
        await session.commit()
    return task_id


async def add_catalog_product(
    session: AsyncSession,
    *,
    track_id: int,
    category_code: str,
    aliases: list[str] | None = None,
    note: str | None = None,
    confirm_sparse: bool = False,
    actor_id: int | None,
    actor_role: str,
    trace_id: str | None = None,
    path: str = "catalog:add",
    trigger_backfill: bool = True,
    client: httpx.AsyncClient | None = None,
    config: CatalogConfig | None = None,
) -> CatalogAddResponse:
    """收录目录：复核 lookup、查重、稀疏确认、审计，并按需创建补采任务。"""
    cfg = config or get_catalog_config()
    existing = await _existing_by_track(session, track_id)
    if existing is not None:
        return CatalogAddResponse(created=False, product=await _item(session, existing))
    category = await _category(session, category_code)
    normalized_aliases = _normalize_aliases(aliases or [], cfg)
    note_text = str(note).strip() if note else None
    if note_text and len(note_text) > cfg.note_max_chars:
        raise CatalogError(422, "invalid_note", f"备注最长 {cfg.note_max_chars} 字")

    settings = get_collector_config().appstore
    own_client = client is None
    active = client or httpx.AsyncClient(timeout=settings.request_timeout_seconds)
    try:
        try:
            lookup = await lookup_product(active, track_id, settings)
        except FetchError as exc:
            logger.warning("catalog lookup failed track_id=%s: %s", track_id, exc)
            raise CatalogError(502, "lookup_failed", "无法从 App Store 获取该产品信息") from exc
        fields = product_fields_from_lookup(lookup)
        if not fields.get("name"):
            raise CatalogError(502, "lookup_failed", "App Store 未返回产品名称")
        if not confirm_sparse:
            source = AppStoreReviewSource(settings, tz_name=get_settings().tz)
            sample, sample_error = await _probe_sample(source, active, track_id, cfg)
            if sample_error is not None:
                raise CatalogError(
                    409,
                    "sample_unavailable",
                    "暂时无法获取该产品评论样本；确认后仍可收录",
                )
            if sample is not None and (sample.reviews_30d or 0) < cfg.sparse_threshold:
                raise CatalogError(
                    409,
                    "sparse_sample",
                    f"该产品近 30 日评论仅 {sample.reviews_30d or 0} 条，"
                    "收录后档案页将显示样本区间不足",
                )
        product = Product(
            itunes_track_id=track_id,
            name=str(fields["name"]),
            bundle_id=fields.get("bundle_id"),
            seller=fields.get("seller"),
            avg_rating=fields.get("avg_rating"),
            rating_count=fields.get("rating_count"),
            current_version=fields.get("current_version"),
            version_date=fields.get("version_date"),
            category_id=int(category.id),
            aliases=normalized_aliases,
            note=note_text,
            added_by=actor_id,
            collect_enabled=True,
            is_active=True,
            last_collect_status="pending" if trigger_backfill else "never",
        )
        session.add(product)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            existing = await _existing_by_track(session, track_id)
            if existing is None:
                raise
            return CatalogAddResponse(created=False, product=await _item(session, existing))
        await session.refresh(product)
    finally:
        if own_client:
            await active.aclose()

    write_audit_event(
        "catalog_product_added",
        result="success",
        user_id=actor_id,
        role=actor_role,
        method="POST" if actor_role == "admin" else "CLI",
        path=path,
        reason=f"product_id={product.id};track_id={track_id};category={category_code}",
        trace_id=trace_id,
        config=get_auth_config(),
    )
    task_id = await _create_backfill_task(session, product) if trigger_backfill else None
    logger.info("catalog product added track_id=%s product_id=%s", track_id, product.id)
    return CatalogAddResponse(
        created=True,
        product=await _item(session, product),
        backfill_task_id=task_id,
    )


async def update_catalog_product(
    session: AsyncSession,
    *,
    product_id: int,
    category_code: str | None = None,
    collect_enabled: bool | None = None,
    note: str | None = None,
    note_provided: bool = False,
    actor_id: int | None,
    actor_role: str,
    trace_id: str | None = None,
    path: str = "catalog:update",
    config: CatalogConfig | None = None,
) -> CatalogProductItem:
    """改品类/启停/备注；分类变更只影响后续聚合，不重写历史。"""
    cfg = config or get_catalog_config()
    product = await session.get(Product, product_id)
    if product is None:
        raise CatalogError(404, "product_not_found", "产品不存在")
    old_category = (
        await session.execute(select(Category.code).where(Category.id == product.category_id))
    ).scalar_one_or_none()
    if category_code is not None:
        category = await _category(session, category_code)
        product.category_id = int(category.id)
    old_enabled = product.collect_enabled
    old_note = product.note
    if collect_enabled is not None:
        product.collect_enabled = collect_enabled
    if note_provided:
        note_text = str(note).strip() if note else None
        if note_text and len(note_text) > cfg.note_max_chars:
            raise CatalogError(422, "invalid_note", f"备注最长 {cfg.note_max_chars} 字")
        product.note = note_text
    await session.commit()

    if category_code is not None and category_code != old_category:
        write_audit_event(
            "catalog_category_changed",
            result="success",
            user_id=actor_id,
            role=actor_role,
            method="PATCH" if actor_role == "admin" else "CLI",
            path=path,
            reason=f"product_id={product_id};before={old_category or ''};after={category_code}",
            trace_id=trace_id,
            config=get_auth_config(),
        )
    if collect_enabled is not None and collect_enabled != old_enabled:
        write_audit_event(
            "catalog_product_enabled" if collect_enabled else "catalog_product_disabled",
            result="success",
            user_id=actor_id,
            role=actor_role,
            method="PATCH" if actor_role == "admin" else "CLI",
            path=path,
            reason=(
                f"product_id={product_id};track_id={product.itunes_track_id};"
                f"before={str(old_enabled).lower()};after={str(bool(collect_enabled)).lower()}"
            ),
            trace_id=trace_id,
            config=get_auth_config(),
        )
    if note_provided:
        write_audit_event(
            "catalog_product_note_updated",
            result="success",
            user_id=actor_id,
            role=actor_role,
            method="PATCH" if actor_role == "admin" else "CLI",
            path=path,
            reason=(
                f"product_id={product_id};before_len={len(old_note or '')};"
                f"after_len={len(product.note or '')}"
            ),
            trace_id=trace_id,
            config=get_auth_config(),
        )
    return await _item(session, product)


async def start_catalog_backfill(
    session: AsyncSession,
    *,
    product_id: int,
    actor_id: int | None,
    actor_role: str,
    config: CatalogConfig | None = None,
) -> int:
    """创建并返回一次单产品补采任务；活跃任务返回 409，超时 running 可重试。"""
    cfg = config or get_catalog_config()
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"catalog_backfill:{product_id}")))
    )
    product = await session.get(Product, product_id, populate_existing=True)
    if product is None:
        raise CatalogError(404, "product_not_found", "产品不存在")
    if not product.is_active:
        raise CatalogError(409, "product_inactive", "产品已停用，不能补采")
    if not product.collect_enabled:
        raise CatalogError(409, "product_disabled", "产品已停用，不能补采")
    if product.last_collect_status in ("pending", "running"):
        latest = (
            await session.execute(
                select(TaskRun)
                .where(
                    TaskRun.trace_id == f"catalog:{product_id}",
                    TaskRun.task_name == CATALOG_BACKFILL_TASK,
                )
                .order_by(TaskRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        stale = (
            latest is not None
            and latest.status == "running"
            and (datetime.now(UTC) - latest.started_at).total_seconds()
            > cfg.backfill_stale_minutes * 60
        )
        if latest is not None and latest.status == "running" and not stale:
            raise CatalogError(409, "backfill_in_progress", "该产品补采正在进行")
    product.last_collect_status = "pending"
    product.last_collect_error = None
    task_id = await _create_backfill_task(session, product, commit=False)
    await session.commit()
    return task_id


async def run_catalog_backfill(product_id: int, task_run_id: int) -> None:
    """后台执行单产品采集 + 定向归一化；不触碰每日采集全局游标。"""
    factory = get_session_factory()
    async with factory() as session:
        product = await session.get(Product, product_id)
        if product is None:
            await _mark_task_failed(session, task_run_id, "product_not_found")
            return
        try:
            if not product.collect_enabled or not product.is_active:
                product.last_collect_status = "failed"
                product.last_collect_error = "product_disabled"
                await session.commit()
                await _mark_task_failed(session, task_run_id, "product_disabled")
                return
            product.last_collect_status = "running"
            product.last_collect_error = None
            await session.commit()
            appstore = get_collector_config().appstore
            source = AppStoreReviewSource(appstore, tz_name=get_settings().tz)
            async with httpx.AsyncClient(timeout=appstore.request_timeout_seconds) as client:
                summary = await collection_service.collect_appstore_reviews(
                    session,
                    source,
                    client=client,
                    only_track_ids=[int(product.itunes_track_id)],
                    standalone=True,
                    task_run_id=task_run_id,
                    trace_id=f"catalog:{product_id}",
                    task_source=CATALOG_BACKFILL_SOURCE,
                )
            if summary.raw_ids:
                await evidence_service.normalize_raw_ids(
                    session,
                    summary.raw_ids,
                    env="live",
                    tz_name=get_settings().tz,
                )
            if summary.products_failed > 0 or summary.status == "failed":
                product.last_collect_status = "failed"
                product.last_collect_error = "采集失败或该产品第 1 页无评论"
            elif summary.products_partial > 0 or summary.status in ("partial", "degraded"):
                product.last_collect_status = "partial"
                product.last_collect_error = "部分评论页失败，已保留成功页"
            else:
                product.last_collect_status = "success"
                product.last_collected_at = datetime.now(UTC)
                product.last_collect_error = None
            await session.commit()
        except Exception as exc:  # noqa: BLE001 - 后台任务必须把状态留痕
            logger.warning(
                "catalog backfill failed product=%s err=%s", product_id, type(exc).__name__
            )
            await session.rollback()
            fresh = await session.get(Product, product_id)
            if fresh is not None:
                fresh.last_collect_status = "failed"
                fresh.last_collect_error = type(exc).__name__
                await session.commit()
            await _mark_task_failed(session, task_run_id, f"catalog_backfill: {type(exc).__name__}")


async def _mark_task_failed(session: AsyncSession, task_run_id: int, error: str) -> None:
    """把仍在 running 的补采 task_run 标 failed，并保留已有 JSON 字段。"""
    run = await session.get(TaskRun, task_run_id)
    if run is None or run.status != "running":
        return
    run.status = "failed"
    run.finished_at = datetime.now(UTC)
    payload: dict[str, object] = {}
    if run.error_message:
        try:
            parsed = json.loads(run.error_message)
            payload = parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            payload = {}
    payload["error"] = error[:300]
    run.error_message = json.dumps(payload, ensure_ascii=False, default=str)
    await session.commit()
