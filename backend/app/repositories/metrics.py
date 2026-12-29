"""指标计算与每日快照的数据库访问（DR-023）。

只做 SQL 聚合、读取与 upsert；公式一律在 `app.pipeline.metrics` 纯函数里算。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Evidence, Product
from app.models.metrics import Snapshot
from app.models.theme import Cluster, ClusterEvidence, Theme

#: 每日指标任务只改写这些状态的簇并写簇级快照；已发布簇在发布时冻结（D17-P4）。
METRICS_CLUSTER_STATUSES = ("draft",)


@dataclass(frozen=True, slots=True)
class ProductWindowRow:
    """某产品在近 N 日窗口内的证据计数与全历史覆盖区间。"""

    product_id: int
    evidence_count_30d: int
    negative_count_30d: int
    coverage_start: date | None
    coverage_end: date | None


@dataclass(frozen=True, slots=True)
class ProductThemeRow:
    """某产品某主题在近 N 日窗口内的负面评论计数与最后一条日期。"""

    product_id: int
    theme_id: int
    theme_code: str
    theme_name: str
    cnt_30d: int
    last_evidence_date: date


@dataclass(frozen=True, slots=True)
class ClusterMemberRow:
    """簇内一条证据的归属信息（趋势只用评论日期，不读正文）。"""

    cluster_id: int
    product_id: int
    review_date: date


@dataclass(frozen=True, slots=True)
class SnapshotRecord:
    """待 upsert 的一行快照。"""

    scope: str
    scope_id: int | None
    snapshot_date: date
    metrics: dict[str, Any]


async def get_data_cutoff(session: AsyncSession) -> date | None:
    """数据截止日 D：全库 `max(evidence.review_date)`；空库返回 None。"""
    value = await session.scalar(select(func.max(Evidence.review_date)))
    return value


async def list_product_ids(session: AsyncSession) -> list[int]:
    """全部产品 ID（升序）；没有证据的产品也写快照，标记样本不足。"""
    rows = (await session.execute(select(Product.id).order_by(Product.id.asc()))).scalars().all()
    return [int(pid) for pid in rows]


async def fetch_product_window_rows(
    session: AsyncSession,
    *,
    window_start: date,
    cutoff: date,
    negative_max_rating: int,
) -> list[ProductWindowRow]:
    """按产品统计：窗口内全部证据数、负面评论数，以及全历史最早/最晚评论日期。"""
    in_window = Evidence.review_date.between(window_start, cutoff)
    is_negative = Evidence.rating.is_not(None) & (Evidence.rating <= negative_max_rating)
    stmt = (
        select(
            Evidence.product_id,
            func.count(Evidence.id).filter(in_window),
            func.count(Evidence.id).filter(in_window, is_negative),
            func.min(Evidence.review_date),
            func.max(Evidence.review_date),
        )
        .group_by(Evidence.product_id)
        .order_by(Evidence.product_id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        ProductWindowRow(
            product_id=int(r[0]),
            evidence_count_30d=int(r[1] or 0),
            negative_count_30d=int(r[2] or 0),
            coverage_start=r[3],
            coverage_end=r[4],
        )
        for r in rows
    ]


async def fetch_product_theme_rows(
    session: AsyncSession,
    *,
    window_start: date,
    cutoff: date,
    negative_max_rating: int,
) -> list[ProductThemeRow]:
    """按产品×主题统计窗口内负面评论条数与最后日期（只取已归类的负面评论）。"""
    stmt = (
        select(
            Evidence.product_id,
            Evidence.theme_id,
            Theme.code,
            Theme.name,
            func.count(Evidence.id),
            func.max(Evidence.review_date),
        )
        .join(Theme, Theme.id == Evidence.theme_id)
        .where(
            Evidence.theme_id.is_not(None),
            Evidence.rating.is_not(None),
            Evidence.rating <= negative_max_rating,
            Evidence.review_date.between(window_start, cutoff),
        )
        .group_by(Evidence.product_id, Evidence.theme_id, Theme.code, Theme.name)
        .order_by(Evidence.product_id.asc(), Evidence.theme_id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        ProductThemeRow(
            product_id=int(r[0]),
            theme_id=int(r[1]),
            theme_code=str(r[2]),
            theme_name=str(r[3]),
            cnt_30d=int(r[4] or 0),
            last_evidence_date=r[5],
        )
        for r in rows
    ]


async def fetch_metrics_clusters(session: AsyncSession) -> list[Cluster]:
    """取本次指标计算要改写的簇：只有草稿簇（按 id 升序）。

    已发布簇的数字在发布时冻结在 cluster 列与 cluster_version 快照里，每日任务不再改写，
    否则首页读的实时列与需求卡读的发布快照会对不上（D17-P4）。
    """
    stmt = (
        select(Cluster)
        .where(Cluster.status.in_(METRICS_CLUSTER_STATUSES))
        .order_by(Cluster.id.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def fetch_cluster_members(session: AsyncSession) -> list[ClusterMemberRow]:
    """取草稿簇的全部成员证据（按簇、证据 ID 排序，保证聚合确定性）。"""
    stmt = (
        select(ClusterEvidence.cluster_id, Evidence.product_id, Evidence.review_date)
        .join(Evidence, Evidence.id == ClusterEvidence.evidence_id)
        .join(Cluster, Cluster.id == ClusterEvidence.cluster_id)
        .where(Cluster.status.in_(METRICS_CLUSTER_STATUSES))
        .order_by(ClusterEvidence.cluster_id.asc(), ClusterEvidence.evidence_id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        ClusterMemberRow(
            cluster_id=int(r[0]),
            product_id=int(r[1]),
            review_date=r[2],
        )
        for r in rows
    ]


async def count_archived_clusters(session: AsyncSession) -> int:
    """统计归档簇数量（用于任务摘要，说明跳过了多少行）。"""
    value = await session.scalar(select(func.count(Cluster.id)).where(Cluster.status == "archived"))
    return int(value or 0)


async def count_published_clusters(session: AsyncSession) -> int:
    """统计已发布簇数量（只用于任务摘要与全局快照；已发布簇不参与每日计算）。"""
    value = await session.scalar(
        select(func.count(Cluster.id)).where(Cluster.status == "published")
    )
    return int(value or 0)


async def upsert_snapshots(session: AsyncSession, records: Sequence[SnapshotRecord]) -> int:
    """按 `(scope, scope_id, snapshot_date)` 批量 upsert 快照。

    走约束名 `uq_snapshot_scope_day`（含 PG15 NULLS NOT DISTINCT），
    保证 `scope='global'`、`scope_id IS NULL` 同日重跑也只更新不重复插入。
    """
    if not records:
        return 0
    insert_stmt = pg_insert(Snapshot).values(
        [
            {
                "scope": rec.scope,
                "scope_id": rec.scope_id,
                "snapshot_date": rec.snapshot_date,
                "metrics": rec.metrics,
            }
            for rec in records
        ]
    )
    upsert_stmt = insert_stmt.on_conflict_do_update(
        constraint="uq_snapshot_scope_day",
        set_={"metrics": insert_stmt.excluded.metrics},
    )
    await session.execute(upsert_stmt)
    return len(records)
