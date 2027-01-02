"""需求卡页（DR-033）公开数据访问。

只做参数化 SQL：读取已发布簇的最新发布快照、归属名称、实时证据成员分页与星级计数。
任何查询都不选择 `evidence.body`，避免评论正文进入公开接口。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Evidence, Product
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.repositories.public_products import PeerProductRow as PeerProductRow


@dataclass(frozen=True, slots=True)
class PublishedClusterSnapshotRow:
    """已发布簇本体 + 最新发布快照行（只对 status='published' 返回）。"""

    cluster_id: int
    cluster_title: str
    cluster_one_liner: str | None
    cluster_category_id: int | None
    cluster_theme_id: int | None
    cluster_counter_evidence: str | None
    version: int
    snapshot: dict[str, Any]


@dataclass(frozen=True, slots=True)
class TaxonomyNames:
    """品类与主题的展示名称（按快照中的归属编号解析）。"""

    category_code: str | None
    category_name: str | None
    theme_code: str | None
    theme_name: str | None


@dataclass(frozen=True, slots=True)
class ClusterEvidenceRow:
    """需求卡证据链条目（分页后的一行），附该产品在当前过滤下的全量条数。"""

    id: int
    product_id: int
    product_name: str
    summary_60: str
    rating: int | None
    review_date: date
    source_url: str
    product_total: int


@dataclass(frozen=True, slots=True)
class TopEvidenceRow:
    """机会简报的证据清单条目：跨产品按低星/新近排序。"""

    id: int
    product_id: int
    product_name: str
    summary_60: str
    rating: int | None
    review_date: date
    source_url: str


@dataclass(frozen=True, slots=True)
class CategoryCoverage:
    """同品类在架产品的评论覆盖边界（用于“为什么现在”的区间标记）。"""

    coverage_start: date | None
    coverage_end: date | None


async def get_published_cluster_snapshot(
    session: AsyncSession, cluster_id: int
) -> PublishedClusterSnapshotRow | None:
    """读取已发布簇及其最新发布快照；草稿/归档/不存在/缺快照均返回 None。"""
    latest_version = (
        select(func.max(ClusterVersion.version))
        .where(ClusterVersion.cluster_id == Cluster.id)
        .correlate(Cluster)
        .scalar_subquery()
    )
    stmt = (
        select(Cluster, ClusterVersion)
        .join(
            ClusterVersion,
            and_(
                ClusterVersion.cluster_id == Cluster.id,
                ClusterVersion.version == latest_version,
            ),
        )
        .where(Cluster.id == cluster_id, Cluster.status == "published")
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    cluster, version = row
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    return PublishedClusterSnapshotRow(
        cluster_id=int(cluster.id),
        cluster_title=cluster.title,
        cluster_one_liner=cluster.one_liner,
        cluster_category_id=(int(cluster.category_id) if cluster.category_id is not None else None),
        cluster_theme_id=int(cluster.theme_id) if cluster.theme_id is not None else None,
        cluster_counter_evidence=cluster.counter_evidence,
        version=int(version.version),
        snapshot=snapshot,
    )


async def get_taxonomy_names(
    session: AsyncSession, *, category_id: int | None, theme_id: int | None
) -> TaxonomyNames:
    """按品类/主题编号取展示名称；缺失编号对应字段返回 None。"""
    category_code: str | None = None
    category_name: str | None = None
    theme_code: str | None = None
    theme_name: str | None = None
    if category_id is not None:
        row = (
            await session.execute(
                select(Category.code, Category.name).where(Category.id == category_id)
            )
        ).first()
        if row is not None:
            category_code, category_name = row[0], row[1]
    if theme_id is not None:
        row = (
            await session.execute(select(Theme.code, Theme.name).where(Theme.id == theme_id))
        ).first()
        if row is not None:
            theme_code, theme_name = row[0], row[1]
    return TaxonomyNames(
        category_code=category_code,
        category_name=category_name,
        theme_code=theme_code,
        theme_name=theme_name,
    )


def _evidence_filters(cluster_id: int, rating: int | None) -> list[Any]:
    """构造实时成员查询条件（旧快照缺 evidence_ids 时回退用）。"""
    conditions: list[Any] = [
        ClusterEvidence.cluster_id == cluster_id,
        Evidence.summary_60.is_not(None),
        func.length(func.btrim(Evidence.summary_60)) > 0,
    ]
    if rating is not None:
        conditions.append(Evidence.rating == rating)
    return conditions


def _snapshot_filters(evidence_ids: Sequence[int], rating: int | None) -> list[Any]:
    """构造快照成员查询条件：按冻结的证据 ID 过滤，不读 cluster_evidence 实时成员。"""
    conditions: list[Any] = [
        Evidence.id.in_(list(evidence_ids)),
        Evidence.summary_60.is_not(None),
        func.length(func.btrim(Evidence.summary_60)) > 0,
    ]
    if rating is not None:
        conditions.append(Evidence.rating == rating)
    return conditions


def _scope_joins(stmt: Any, evidence_ids: Sequence[int] | None) -> Any:
    """快照成员模式无需 join cluster_evidence；旧快照回退实时成员时保留 join。"""
    if evidence_ids is None:
        return stmt.join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id)
    return stmt


async def count_cluster_evidence(
    session: AsyncSession,
    *,
    cluster_id: int,
    rating: int | None,
    evidence_ids: Sequence[int] | None = None,
) -> int:
    """统计簇内证据在指定星级过滤下的总条数（优先按发布快照冻结成员）。"""
    if evidence_ids is not None and not evidence_ids:
        return 0
    filters = (
        _snapshot_filters(evidence_ids, rating)
        if evidence_ids is not None
        else _evidence_filters(cluster_id, rating)
    )
    stmt = _scope_joins(select(func.count()).select_from(Evidence), evidence_ids).where(*filters)
    return int((await session.execute(stmt)).scalar_one())


async def count_cluster_evidence_between(
    session: AsyncSession,
    *,
    cluster_id: int,
    evidence_ids: Sequence[int] | None,
    start: date,
    end: date,
) -> int:
    """统计簇内指定业务日区间（含首尾）内、公开可见的证据条数。"""
    if evidence_ids is not None and not evidence_ids:
        return 0
    filters = (
        _snapshot_filters(evidence_ids, None)
        if evidence_ids is not None
        else _evidence_filters(cluster_id, None)
    )
    filters.append(Evidence.review_date.between(start, end))
    stmt = _scope_joins(select(func.count()).select_from(Evidence), evidence_ids).where(*filters)
    return int((await session.execute(stmt)).scalar_one())


async def count_recent_theme_evidence(
    session: AsyncSession,
    *,
    category_id: int,
    theme_id: int,
    start: date,
    end: date,
) -> int:
    """统计同品类同主题、在架产品的公开证据条数（“为什么现在”的市场信号）。"""
    stmt = (
        select(func.count())
        .select_from(Evidence)
        .join(Product, Product.id == Evidence.product_id)
        .where(
            Product.category_id == category_id,
            Product.is_active.is_(True),
            Evidence.theme_id == theme_id,
            Evidence.summary_60.is_not(None),
            func.length(func.btrim(Evidence.summary_60)) > 0,
            Evidence.review_date.between(start, end),
        )
    )
    return int((await session.execute(stmt)).scalar_one())


async def get_category_coverage(session: AsyncSession, *, category_id: int) -> CategoryCoverage:
    """取同品类在架产品的最早覆盖起点与最晚覆盖终点。"""
    row = (
        await session.execute(
            select(
                func.min(Product.coverage_start),
                func.max(Product.coverage_end),
            ).where(
                Product.category_id == category_id,
                Product.is_active.is_(True),
            )
        )
    ).first()
    if row is None:
        return CategoryCoverage(coverage_start=None, coverage_end=None)
    return CategoryCoverage(coverage_start=row[0], coverage_end=row[1])


async def list_cluster_top_evidence(
    session: AsyncSession,
    *,
    cluster_id: int,
    evidence_ids: Sequence[int] | None,
    limit: int,
) -> list[TopEvidenceRow]:
    """取机会简报的“最硬”证据：跨产品按低星优先、日期倒序、编号倒序。"""
    if evidence_ids is not None and not evidence_ids:
        return []
    filters = (
        _snapshot_filters(evidence_ids, None)
        if evidence_ids is not None
        else _evidence_filters(cluster_id, None)
    )
    stmt = (
        select(
            Evidence.id,
            Evidence.product_id,
            Product.name,
            Evidence.summary_60,
            Evidence.rating,
            Evidence.review_date,
            Evidence.source_url,
        )
        .join(Product, Product.id == Evidence.product_id)
        .where(*filters)
    )
    if evidence_ids is None:
        stmt = stmt.join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id)
    stmt = stmt.order_by(
        Evidence.rating.asc().nulls_last(),
        Evidence.review_date.desc(),
        Evidence.id.desc(),
    ).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [
        TopEvidenceRow(
            id=int(row[0]),
            product_id=int(row[1]),
            product_name=str(row[2]),
            summary_60=str(row[3]),
            rating=int(row[4]) if row[4] is not None else None,
            review_date=row[5],
            source_url=str(row[6]),
        )
        for row in rows
    ]


async def list_cluster_evidence_page(
    session: AsyncSession,
    *,
    cluster_id: int,
    rating: int | None,
    limit: int,
    offset: int,
    evidence_ids: Sequence[int] | None = None,
) -> list[ClusterEvidenceRow]:
    """按产品分组口径分页取证据：组间按过滤后总条数降序→产品编号升序，组内日期/编号倒序。"""
    if evidence_ids is not None and not evidence_ids:
        return []
    filters = (
        _snapshot_filters(evidence_ids, rating)
        if evidence_ids is not None
        else _evidence_filters(cluster_id, rating)
    )
    pair_totals = (
        _scope_joins(
            select(
                Evidence.product_id.label("product_id"),
                func.count().label("cnt"),
            ).select_from(Evidence),
            evidence_ids,
        )
        .where(*filters)
        .group_by(Evidence.product_id)
        .subquery()
    )
    stmt = select(
        Evidence.id,
        Evidence.product_id,
        Product.name,
        Evidence.summary_60,
        Evidence.rating,
        Evidence.review_date,
        Evidence.source_url,
        pair_totals.c.cnt,
    )
    stmt = _scope_joins(stmt, evidence_ids)
    stmt = (
        stmt.join(Product, Product.id == Evidence.product_id)
        .join(pair_totals, pair_totals.c.product_id == Evidence.product_id)
        .where(*filters)
        .order_by(
            pair_totals.c.cnt.desc(),
            Evidence.product_id.asc(),
            Evidence.review_date.desc(),
            Evidence.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    result: list[ClusterEvidenceRow] = []
    for row in rows:
        (
            ev_id,
            product_id,
            product_name,
            summary,
            ev_rating,
            review_date,
            source_url,
            product_total,
        ) = row
        result.append(
            ClusterEvidenceRow(
                id=int(ev_id),
                product_id=int(product_id),
                product_name=str(product_name),
                summary_60=str(summary),
                rating=int(ev_rating) if ev_rating is not None else None,
                review_date=review_date,
                source_url=str(source_url),
                product_total=int(product_total),
            )
        )
    return result


async def get_cluster_rating_counts(
    session: AsyncSession,
    cluster_id: int,
    *,
    evidence_ids: Sequence[int] | None = None,
) -> dict[str, int]:
    """按星级统计簇内证据条数；固定含 `all` 与 1-5 星六个键，缺失为 0。"""
    counts: dict[str, int] = {"all": 0, **{str(rating): 0 for rating in range(1, 6)}}
    if evidence_ids is not None and not evidence_ids:
        return counts
    stmt = select(Evidence.rating, func.count()).select_from(Evidence)
    if evidence_ids is not None:
        stmt = stmt.where(Evidence.id.in_(list(evidence_ids)))
    else:
        stmt = stmt.join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id).where(
            ClusterEvidence.cluster_id == cluster_id
        )
    stmt = stmt.group_by(Evidence.rating)
    for ev_rating, cnt in (await session.execute(stmt)).all():
        counts["all"] += int(cnt)
        if ev_rating is not None and 1 <= int(ev_rating) <= 5:
            counts[str(int(ev_rating))] += int(cnt)
    return counts


async def list_cluster_evidence_ids(session: AsyncSession, cluster_id: int) -> list[int]:
    """旧快照缺 evidence_ids 时，回退读取 cluster_evidence 实时成员证据 ID。"""
    rows = (
        await session.execute(
            select(ClusterEvidence.evidence_id)
            .where(ClusterEvidence.cluster_id == cluster_id)
            .order_by(ClusterEvidence.evidence_id.asc())
        )
    ).scalars()
    return sorted({int(item) for item in rows if int(item) > 0})


async def list_cluster_member_product_ids(
    session: AsyncSession,
    cluster_id: int,
    *,
    evidence_ids: Sequence[int] | None = None,
) -> set[int]:
    """取簇内证据涉及的产品编号集合（用于排除同赛道参照候选）。"""
    if evidence_ids is not None and not evidence_ids:
        return set()
    stmt = select(Evidence.product_id).distinct().select_from(Evidence)
    if evidence_ids is not None:
        stmt = stmt.where(Evidence.id.in_(list(evidence_ids)))
    else:
        stmt = stmt.join(ClusterEvidence, ClusterEvidence.evidence_id == Evidence.id).where(
            ClusterEvidence.cluster_id == cluster_id
        )
    return {int(pid) for pid in (await session.execute(stmt)).scalars().all()}
