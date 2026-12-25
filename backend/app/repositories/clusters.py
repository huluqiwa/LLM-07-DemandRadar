"""需求簇的数据库查询（DR-022）。

- 待归簇证据、同组配对边（pgvector 余弦距离在库内算）；
- 归簇前的分类计数（未归类 / 无向量 / 无品类 / 已入簇）；
- 前台只读入口 `list_published_clusters`：**强制 `status = 'published'`**，草稿与归档永不返回。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import BigInteger, Float, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Evidence, Product
from app.models.theme import Cluster, ClusterEvidence, Theme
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
    stmt = (
        select(Cluster)
        .where(Cluster.status == "published")
        .order_by(
            Cluster.gap_score.desc().nulls_last(),
            Cluster.evidence_count.desc().nulls_last(),
            Cluster.updated_at.desc(),
            Cluster.id.asc(),
        )
    )
    return list((await session.execute(stmt)).scalars().all())
