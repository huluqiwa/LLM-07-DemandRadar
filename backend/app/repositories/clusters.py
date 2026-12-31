"""需求簇的数据库查询（DR-022）。

- 待归簇证据、同组配对边（pgvector 余弦距离在库内算）；
- 归簇前的分类计数（未归类 / 无向量 / 无品类 / 已入簇）；
- 前台只读入口 `list_published_clusters`：**强制 `status = 'published'`**，草稿与归档永不返回。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import BigInteger, Float, Integer, Numeric, and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Evidence, Product
from app.models.theme import Cluster, ClusterEvidence, ClusterVersion, Theme
from app.pipeline.clustering import PairEdge


@dataclass(frozen=True, slots=True)
class PipelineCounts:
    """归簇前的证据分类计数（互斥，合计等于全部证据数）。"""

    total: int
    skipped_no_theme: int
    skipped_no_embedding: int
    skipped_no_category: int
    already_clustered: int
    eligible: int


@dataclass(frozen=True, slots=True)
class PendingEvidenceRow:
    """一条待归簇证据的归簇所需字段（不含向量本体与正文）。"""

    evidence_id: int
    product_id: int
    category_id: int
    theme_id: int
    review_date: date
    summary_60: str | None
    theme_name: str
    category_name: str


@dataclass(frozen=True, slots=True)
class PublicClusterRow:
    """前台榜单卡片所需的已发布簇字段（不含评论正文）。"""

    id: int
    title: str
    one_liner: str | None
    theme_code: str | None
    theme_name: str | None
    category_code: str | None
    category_name: str | None
    gap_score: float | None
    trend: str | None
    signal_level: str | None
    evidence_count: int
    product_count: int
    coverage_start: date | None
    coverage_end: date | None


#: 首页排序口径（design.md §4.5），列表与分页查询共用，避免两处漂移。
_PUBLISHED_CLUSTER_ORDER = (
    Cluster.gap_score.desc().nulls_last(),
    Cluster.evidence_count.desc().nulls_last(),
    Cluster.updated_at.desc(),
    Cluster.id.asc(),
)


_PENDING_FILTERS = (
    Evidence.theme_id.is_not(None),
    Evidence.embedding.is_not(None),
    Product.category_id.is_not(None),
)


async def get_pipeline_counts(session: AsyncSession) -> PipelineCounts:
    """统计全部证据中：未归类 / 无向量 / 无品类 / 已入簇 / 可归簇的数量。"""
    pending_pred = (
        ~select(ClusterEvidence.evidence_id)
        .where(ClusterEvidence.evidence_id == Evidence.id)
        .exists()
    )
    row = (
        await session.execute(
            select(
                func.count(Evidence.id),
                func.count(Evidence.id).filter(Evidence.theme_id.is_(None)),
                func.count(Evidence.id).filter(
                    Evidence.theme_id.is_not(None), Evidence.embedding.is_(None)
                ),
                func.count(Evidence.id).filter(
                    Evidence.theme_id.is_not(None),
                    Evidence.embedding.is_not(None),
                    Product.category_id.is_(None),
                ),
                func.count(Evidence.id).filter(*_PENDING_FILTERS, ~pending_pred),
                func.count(Evidence.id).filter(*_PENDING_FILTERS, pending_pred),
            ).join(Product, Product.id == Evidence.product_id)
        )
    ).one()
    total = int(row[0] or 0)
    no_theme = int(row[1] or 0)
    no_embedding = int(row[2] or 0)
    no_category = int(row[3] or 0)
    clustered = int(row[4] or 0)
    eligible = int(row[5] or 0)
    return PipelineCounts(
        total=total,
        skipped_no_theme=no_theme,
        skipped_no_embedding=no_embedding,
        skipped_no_category=no_category,
        already_clustered=clustered,
        eligible=eligible,
    )


async def fetch_pending_evidences(session: AsyncSession) -> list[PendingEvidenceRow]:
    """取「已归类 + 有向量 + 有品类 + 尚未入任何簇」的证据，按证据 ID 升序。"""
    existential = (
        ~select(ClusterEvidence.evidence_id)
        .where(ClusterEvidence.evidence_id == Evidence.id)
        .exists()
    )
    stmt = (
        select(
            Evidence.id,
            Evidence.product_id,
            Product.category_id,
            Evidence.theme_id,
            Evidence.review_date,
            Evidence.summary_60,
            Theme.name,
            Category.name,
        )
        .join(Product, Product.id == Evidence.product_id)
        .join(Theme, Theme.id == Evidence.theme_id)
        .join(Category, Category.id == Product.category_id)
        .where(*_PENDING_FILTERS, existential)
        .order_by(Evidence.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        PendingEvidenceRow(
            evidence_id=int(r[0]),
            product_id=int(r[1]),
            category_id=int(r[2]),
            theme_id=int(r[3]),
            review_date=r[4],
            summary_60=r[5],
            theme_name=str(r[6]),
            category_name=str(r[7]),
        )
        for r in rows
    ]


async def fetch_pair_edges(session: AsyncSession, threshold: float) -> list[PairEdge]:
    """在库内计算同品类同主题、`a.id < b.id` 且余弦相似度达到阈值的配对边。

    用 MATERIALIZED CTE 先固定待归簇集合并强制走顺序/哈希连接（不依赖近似 HNSW 范围扫描），
    保证阈值内的边不被索引截断；相似度容差与 `is_threshold_met` 对齐（含 1e-9）。
    """
    stmt = text(
        """
        WITH pending AS MATERIALIZED (
            SELECT e.id, e.theme_id, p.category_id, e.embedding
            FROM evidence e
            JOIN product p ON p.id = e.product_id
            WHERE e.theme_id IS NOT NULL
              AND e.embedding IS NOT NULL
              AND p.category_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM cluster_evidence ce WHERE ce.evidence_id = e.id
              )
        )
        SELECT a.id AS a_id, b.id AS b_id,
               (1 - (a.embedding <=> b.embedding))::double precision AS similarity
        FROM pending a
        JOIN pending b
          ON a.theme_id = b.theme_id
         AND a.category_id = b.category_id
         AND a.id < b.id
        WHERE (a.embedding <=> b.embedding) <= :max_distance
        ORDER BY a.id, b.id
        """
    ).columns(a_id=BigInteger(), b_id=BigInteger(), similarity=Float())
    max_distance = 1.0 - threshold + 1e-9
    rows = (await session.execute(stmt, {"max_distance": max_distance})).all()
    return [PairEdge(a_id=int(r[0]), b_id=int(r[1]), similarity=float(r[2])) for r in rows]


async def list_published_clusters(session: AsyncSession) -> list[Cluster]:
    """前台只读入口：只返回 `status='published'` 的簇（草稿/归档永不出现）。

    排序口径（design.md §4.5）：gap_score DESC → evidence_count DESC → updated_at DESC → id ASC。
    """
    stmt = select(Cluster).where(Cluster.status == "published").order_by(*_PUBLISHED_CLUSTER_ORDER)
    return list((await session.execute(stmt)).scalars().all())


def _snapshot_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _snapshot_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _snapshot_int(value: object, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _snapshot_date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _latest_version_correlate() -> object:
    """每个簇最新发布版本号的关联子查询（配合 Cluster 外表）。"""
    return (
        select(func.max(ClusterVersion.version))
        .where(ClusterVersion.cluster_id == Cluster.id)
        .correlate(Cluster)
        .scalar_subquery()
    )


def _snapshot_category_id() -> Any:
    return func.cast(ClusterVersion.snapshot["category_id"].astext, BigInteger)


def _snapshot_theme_id() -> Any:
    return func.cast(ClusterVersion.snapshot["theme_id"].astext, BigInteger)


def _snapshot_gap() -> Any:
    return func.cast(ClusterVersion.snapshot["gap_score"].astext, Numeric)


def _snapshot_evidence_count() -> Any:
    return func.cast(ClusterVersion.snapshot["evidence_count"].astext, Integer)


async def _taxonomy_maps(
    session: AsyncSession,
) -> tuple[dict[int, tuple[str | None, str | None]], dict[int, tuple[str | None, str | None]]]:
    """小表分类/主题名称字典（13 条量级），避免为了快照字段做多表联查。"""
    categories: dict[int, tuple[str | None, str | None]] = {}
    themes: dict[int, tuple[str | None, str | None]] = {}
    for row in (await session.execute(select(Category.id, Category.code, Category.name))).all():
        categories[int(row[0])] = (str(row[1]) if row[1] is not None else None, str(row[2]))
    for row in (await session.execute(select(Theme.id, Theme.code, Theme.name))).all():
        themes[int(row[0])] = (str(row[1]) if row[1] is not None else None, str(row[2]))
    return categories, themes


async def list_published_clusters_page(
    session: AsyncSession, *, limit: int, offset: int
) -> list[PublicClusterRow]:
    """按最新已发布快照分页取已发布簇（DR-043 双态：前台不读工作列）。

    排序：快照 gap_score DESC NULLS LAST → 快照 evidence_count DESC → 发布版本时间 DESC → id ASC。
    """
    latest = _latest_version_correlate()
    stmt = (
        select(Cluster.id, ClusterVersion.snapshot)
        .join(
            ClusterVersion,
            and_(
                ClusterVersion.cluster_id == Cluster.id,
                ClusterVersion.version == latest,
            ),
        )
        .where(Cluster.status == "published")
        .order_by(
            _snapshot_gap().desc().nulls_last(),
            _snapshot_evidence_count().desc().nulls_last(),
            ClusterVersion.published_at.desc(),
            Cluster.id.asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).all()
    categories, themes = await _taxonomy_maps(session)
    result: list[PublicClusterRow] = []
    for cluster_id, snapshot in rows:
        snap = snapshot if isinstance(snapshot, dict) else {}
        category_id = _snapshot_int(snap.get("category_id"), 0)
        theme_id = _snapshot_int(snap.get("theme_id"), 0)
        category_code, category_name = categories.get(category_id, (None, None))
        theme_code, theme_name = themes.get(theme_id, (None, None))
        result.append(
            PublicClusterRow(
                id=int(cluster_id),
                title=_snapshot_text(snap.get("title")) or "",
                one_liner=_snapshot_text(snap.get("one_liner")),
                theme_code=theme_code,
                theme_name=theme_name,
                category_code=category_code,
                category_name=category_name,
                gap_score=_snapshot_float(snap.get("gap_score")),
                trend=_snapshot_text(snap.get("trend")),
                signal_level=_snapshot_text(snap.get("signal_level")),
                evidence_count=_snapshot_int(snap.get("evidence_count"), 0),
                product_count=_snapshot_int(snap.get("product_count"), 0),
                coverage_start=_snapshot_date(snap.get("coverage_start")),
                coverage_end=_snapshot_date(snap.get("coverage_end")),
            )
        )
    return result


async def count_published_clusters(session: AsyncSession) -> int:
    """已发布且已有发布快照的簇总数（前台只读口径，草稿/归档/缺快照不计）。"""
    latest = _latest_version_correlate()
    stmt = (
        select(func.count(Cluster.id))
        .join(
            ClusterVersion,
            and_(
                ClusterVersion.cluster_id == Cluster.id,
                ClusterVersion.version == latest,
            ),
        )
        .where(Cluster.status == "published")
    )
    return int((await session.execute(stmt)).scalar_one())


async def get_latest_review_date(session: AsyncSession) -> date | None:
    """业务日：全部证据中最大的评论发布日期（不读系统当前日期）。"""
    stmt = select(func.max(Evidence.review_date))
    return (await session.execute(stmt)).scalar_one()
