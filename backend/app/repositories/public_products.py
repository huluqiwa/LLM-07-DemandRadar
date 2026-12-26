"""竞品档案页（DR-032）的公开数据访问。

只做参数化 SQL 查询：产品头、最新产品快照、同品类产品快照、原声摘要与主题证据分页。
任何查询都不选择 `evidence.body`，避免评论原文进入公开接口。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Evidence, Product
from app.models.metrics import Snapshot


@dataclass(frozen=True, slots=True)
class ProductProfileRow:
    """竞品档案头信息 + 最新产品快照。"""

    id: int
    name: str
    category_id: int | None
    category_code: str | None
    category_name: str | None
    avg_rating: float | None
    rating_count: int | None
    coverage_start: date | None
    coverage_end: date | None
    collect_enabled: bool
    is_active: bool
    snapshot_date: date | None
    metrics: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class PeerProductRow:
    """同品类横向对照 / 替代候选所需的单个产品快照。"""

    id: int
    name: str
    avg_rating: float | None
    coverage_start: date | None
    coverage_end: date | None
    snapshot_date: date | None
    metrics: dict[str, Any] | None
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class PublicEvidenceRow:
    """公开证据条目：只有摘要与溯源字段，没有评论正文。"""

    id: int
    summary_60: str
    rating: int | None
    review_date: date
    source_url: str


async def get_product_profile_row(
    session: AsyncSession, product_id: int
) -> ProductProfileRow | None:
    """读取产品头信息、品类与最新一天的产品快照；不存在返回 None。"""
    latest_snapshot_date = (
        select(func.max(Snapshot.snapshot_date))
        .where(Snapshot.scope == "product", Snapshot.scope_id == Product.id)
        .correlate(Product)
        .scalar_subquery()
    )
    stmt = (
        select(
            Product,
            Category.code,
            Category.name,
            Snapshot.snapshot_date,
            Snapshot.metrics,
        )
        .outerjoin(Category, Category.id == Product.category_id)
        .outerjoin(
            Snapshot,
            and_(
                Snapshot.scope == "product",
                Snapshot.scope_id == Product.id,
                Snapshot.snapshot_date == latest_snapshot_date,
            ),
        )
        .where(Product.id == product_id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    product, category_code, category_name, snapshot_date, metrics = row
    return ProductProfileRow(
        id=int(product.id),
        name=product.name,
        category_id=int(product.category_id) if product.category_id is not None else None,
        category_code=category_code,
        category_name=category_name,
        avg_rating=float(product.avg_rating) if product.avg_rating is not None else None,
        rating_count=int(product.rating_count) if product.rating_count is not None else None,
        coverage_start=product.coverage_start,
        coverage_end=product.coverage_end,
        collect_enabled=bool(product.collect_enabled),
        is_active=bool(product.is_active),
        snapshot_date=snapshot_date,
        metrics=metrics if isinstance(metrics, dict) else None,
    )


async def product_exists(session: AsyncSession, product_id: int) -> bool:
    """产品是否存在（用于下钻接口先判 404，不返回任何产品内容）。"""
    stmt = select(Product.id).where(Product.id == product_id)
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def list_category_peer_rows(session: AsyncSession, category_id: int) -> list[PeerProductRow]:
    """取同品类全部产品及其最新一天产品快照（按 product.id 升序）。"""
    latest = (
        select(
            Snapshot.scope_id.label("product_id"),
            func.max(Snapshot.snapshot_date).label("snapshot_date"),
        )
        .where(Snapshot.scope == "product")
        .group_by(Snapshot.scope_id)
        .subquery()
    )
    stmt = (
        select(
            Product,
            Snapshot.snapshot_date,
            Snapshot.metrics,
        )
        .outerjoin(latest, latest.c.product_id == Product.id)
        .outerjoin(
            Snapshot,
            and_(
                Snapshot.scope == "product",
                Snapshot.scope_id == Product.id,
                Snapshot.snapshot_date == latest.c.snapshot_date,
            ),
        )
        .where(Product.category_id == category_id)
        .order_by(Product.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        PeerProductRow(
            id=int(product.id),
            name=product.name,
            avg_rating=float(product.avg_rating) if product.avg_rating is not None else None,
            coverage_start=product.coverage_start,
            coverage_end=product.coverage_end,
            snapshot_date=snapshot_date,
            metrics=metrics if isinstance(metrics, dict) else None,
            is_active=bool(product.is_active),
        )
        for product, snapshot_date, metrics in rows
    ]


async def list_top_negative_evidence(
    session: AsyncSession,
    *,
    product_id: int,
    window_start: date,
    window_end: date,
    limit: int,
) -> list[PublicEvidenceRow]:
    """取近 30 日低星原声：评分升序（1 星优先）→ 日期倒序 → id 倒序。"""
    stmt = (
        select(
            Evidence.id,
            Evidence.summary_60,
            Evidence.rating,
            Evidence.review_date,
            Evidence.source_url,
        )
        .where(
            Evidence.product_id == product_id,
            Evidence.rating.is_not(None),
            Evidence.rating <= 3,
            Evidence.summary_60.is_not(None),
            func.length(func.btrim(Evidence.summary_60)) > 0,
            Evidence.review_date.between(window_start, window_end),
        )
        .order_by(Evidence.rating.asc(), Evidence.review_date.desc(), Evidence.id.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        PublicEvidenceRow(
            id=int(ev_id),
            summary_60=str(summary),
            rating=int(rating) if rating is not None else None,
            review_date=review_date,
            source_url=source_url,
        )
        for ev_id, summary, rating, review_date, source_url in rows
    ]


async def list_theme_evidence_page(
    session: AsyncSession,
    *,
    product_id: int,
    theme_id: int | None,
    unclassified: bool,
    rating: int | None,
    limit: int,
    offset: int,
) -> tuple[list[PublicEvidenceRow], int]:
    """按产品、主题（或未归类）与星级过滤取证据摘要，返回本页与总数。"""
    filters = [
        Evidence.product_id == product_id,
        Evidence.summary_60.is_not(None),
        func.length(func.btrim(Evidence.summary_60)) > 0,
    ]
    if unclassified:
        filters.append(Evidence.theme_id.is_(None))
    else:
        filters.append(Evidence.theme_id == theme_id)
    if rating is not None:
        filters.append(Evidence.rating == rating)

    total_stmt = select(func.count()).select_from(Evidence).where(*filters)
    total = int((await session.execute(total_stmt)).scalar_one())

    stmt = (
        select(
            Evidence.id,
            Evidence.summary_60,
            Evidence.rating,
            Evidence.review_date,
            Evidence.source_url,
        )
        .where(*filters)
        .order_by(Evidence.review_date.desc(), Evidence.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).all()
    items = [
        PublicEvidenceRow(
            id=int(ev_id),
            summary_60=str(summary),
            rating=int(rating_value) if rating_value is not None else None,
            review_date=review_date,
            source_url=source_url,
        )
        for ev_id, summary, rating_value, review_date, source_url in rows
    ]
    return items, total
