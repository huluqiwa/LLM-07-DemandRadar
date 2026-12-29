"""搜索三分支的只读查询与候选池写入（DR-034）。

- 只读取 `cluster.status='published'` 的公开簇；
- 最硬证据只取摘要与溯源列，不读取评论正文；
- 所有 SQL 走参数化查询。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import and_, case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Evidence, Product
from app.models.search import IntentTerm
from app.models.theme import Cluster, Theme
from app.models.users import Feedback, SearchLog
from app.repositories.clusters import PublicClusterRow

_CLUSTER_ORDER = (
    Cluster.gap_score.desc().nulls_last(),
    Cluster.evidence_count.desc().nulls_last(),
    Cluster.updated_at.desc(),
    Cluster.id.asc(),
)


@dataclass(frozen=True, slots=True)
class ProductNameRow:
    """产品匹配所需的名称字段。"""

    id: int
    name: str
    name_en: str | None
    aliases: list[str] | None
    is_active: bool


@dataclass(frozen=True, slots=True)
class CategoryRow:
    """启用品类的名称与编码。"""

    id: int
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class IntentTermRow:
    """启用的意图词条。"""

    id: int
    term: str
    term_type: str
    category_id: int | None
    weight: float


@dataclass(frozen=True, slots=True)
class ThemeKeyRow:
    """启用主题的关键词与优先级。"""

    id: int
    code: str
    name: str
    keywords: list[str] | None
    priority: int


@dataclass(frozen=True, slots=True)
class ProductBriefRow:
    """纠错与跳转需要的产品最小字段。"""

    id: int
    name: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class VerifyProductRow:
    """按产品聚合的负面证据条数。"""

    product_id: int
    name: str
    evidence_count: int


@dataclass(frozen=True, slots=True)
class HardEvidenceRow:
    """最硬证据的公开字段（无评论正文）。"""

    id: int
    product_id: int
    product_name: str
    rating: int | None
    review_date: date
    summary_60: str
    source_url: str


@dataclass(frozen=True, slots=True)
class ThemeChangeRow:
    """一个主题在最近窗口与前窗口的负面证据条数。"""

    theme_id: int
    theme_name: str
    recent_count: int
    previous_count: int


@dataclass(frozen=True, slots=True)
class ExploreStatsRow:
    """品类赛道判断的聚合字段。"""

    cluster_count: int
    top_theme_name: str | None
    top_gap_score: float | None


def _to_cluster_row(
    cluster: Cluster,
    theme_code: str | None,
    theme_name: str | None,
    category_code: str | None,
    category_name: str | None,
) -> PublicClusterRow:
    """把 ORM 行转换为首页卡片同款只读结构。"""
    return PublicClusterRow(
        id=int(cluster.id),
        title=cluster.title,
        one_liner=cluster.one_liner,
        theme_code=theme_code,
        theme_name=theme_name,
        category_code=category_code,
        category_name=category_name,
        gap_score=float(cluster.gap_score) if cluster.gap_score is not None else None,
        trend=cluster.trend,
        signal_level=cluster.signal_level,
        evidence_count=int(cluster.evidence_count or 0),
        product_count=int(cluster.product_count or 0),
        coverage_start=cluster.coverage_start,
        coverage_end=cluster.coverage_end,
    )


def _cluster_select() -> Any:
    """已发布簇的公共选择列（带主题与品类名称）。"""
    return (
        select(
            Cluster,
            Theme.code,
            Theme.name,
            Category.code,
            Category.name,
        )
        .outerjoin(Theme, Theme.id == Cluster.theme_id)
        .outerjoin(Category, Category.id == Cluster.category_id)
    )


async def list_products_for_matching(session: AsyncSession) -> list[ProductNameRow]:
    """读取全部产品的名称、英文名与别名，用于产品信号打分。"""
    stmt = select(
        Product.id,
        Product.name,
        Product.name_en,
        Product.aliases,
        Product.is_active,
    ).order_by(Product.id.asc())
    rows = (await session.execute(stmt)).all()
    return [
        ProductNameRow(
            id=int(row.id),
            name=str(row.name),
            name_en=row.name_en,
            aliases=list(row.aliases) if row.aliases is not None else None,
            is_active=bool(row.is_active),
        )
        for row in rows
    ]


async def list_categories(session: AsyncSession) -> list[CategoryRow]:
    """读取启用品类。"""
    stmt = (
        select(Category.id, Category.code, Category.name)
        .where(Category.is_active.is_(True))
        .order_by(Category.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [CategoryRow(id=int(r.id), code=str(r.code), name=str(r.name)) for r in rows]


async def list_enabled_intent_terms(session: AsyncSession) -> list[IntentTermRow]:
    """读取启用的意图词条。"""
    stmt = (
        select(
            IntentTerm.id,
            IntentTerm.term,
            IntentTerm.term_type,
            IntentTerm.category_id,
            IntentTerm.weight,
        )
        .where(IntentTerm.is_active.is_(True))
        .order_by(IntentTerm.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        IntentTermRow(
            id=int(r.id),
            term=str(r.term),
            term_type=str(r.term_type),
            category_id=int(r.category_id) if r.category_id is not None else None,
            weight=float(r.weight),
        )
        for r in rows
    ]


async def list_themes_for_matching(session: AsyncSession) -> list[ThemeKeyRow]:
    """读取启用主题的关键词与优先级。"""
    stmt = (
        select(Theme.id, Theme.code, Theme.name, Theme.keywords, Theme.priority)
        .where(Theme.is_active.is_(True))
        .order_by(Theme.priority.desc(), Theme.id.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        ThemeKeyRow(
            id=int(r.id),
            code=str(r.code),
            name=str(r.name),
            keywords=list(r.keywords) if r.keywords is not None else None,
            priority=int(r.priority),
        )
        for r in rows
    ]


async def list_active_product_options(
    session: AsyncSession, *, limit: int
) -> list[ProductBriefRow]:
    """读取启用产品下拉选项（按名称、id 升序）。"""
    stmt = (
        select(Product.id, Product.name, Product.is_active)
        .where(Product.is_active.is_(True))
        .order_by(Product.name.asc(), Product.id.asc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        ProductBriefRow(id=int(r.id), name=str(r.name), is_active=bool(r.is_active)) for r in rows
    ]


async def get_product_brief(session: AsyncSession, product_id: int) -> ProductBriefRow | None:
    """按 id 读取产品最简字段；无记录返回 None。"""
    stmt = select(Product.id, Product.name, Product.is_active).where(Product.id == product_id)
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    return ProductBriefRow(id=int(row.id), name=str(row.name), is_active=bool(row.is_active))


async def list_verify_product_counts(
    session: AsyncSession,
    *,
    theme_id: int,
    category_id: int | None,
    window_start: date,
    window_end: date,
) -> list[VerifyProductRow]:
    """按产品统计窗口内的负面证据条数，条数降序、产品 id 升序。"""
    count_expr = func.count(Evidence.id)
    stmt = (
        select(Product.id, Product.name, count_expr.label("evidence_count"))
        .join(Evidence, Evidence.product_id == Product.id)
        .where(
            Product.is_active.is_(True),
            Evidence.theme_id == theme_id,
            Evidence.rating.is_not(None),
            Evidence.rating <= 3,
            Evidence.review_date >= window_start,
            Evidence.review_date <= window_end,
        )
    )
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    stmt = stmt.group_by(Product.id, Product.name).order_by(count_expr.desc(), Product.id.asc())
    rows = (await session.execute(stmt)).all()
    return [
        VerifyProductRow(
            product_id=int(r.id),
            name=str(r.name),
            evidence_count=int(r.evidence_count),
        )
        for r in rows
    ]


async def count_active_products_in_category(session: AsyncSession, category_id: int | None) -> int:
    """统计品类内启用产品数；category_id 为空时统计全部启用产品。"""
    stmt = select(func.count(Product.id)).where(Product.is_active.is_(True))
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    return int((await session.execute(stmt)).scalar_one())


async def list_hard_evidence(
    session: AsyncSession,
    *,
    theme_id: int,
    category_id: int | None,
    window_start: date,
    window_end: date,
    limit: int,
) -> list[HardEvidenceRow]:
    """取最硬的若干条证据：只选摘要与溯源列，不碰评论正文。"""
    stmt = (
        select(
            Evidence.id,
            Product.id,
            Product.name,
            Evidence.rating,
            Evidence.review_date,
            Evidence.summary_60,
            Evidence.source_url,
        )
        .join(Product, Product.id == Evidence.product_id)
        .where(
            Product.is_active.is_(True),
            Evidence.theme_id == theme_id,
            Evidence.rating.is_not(None),
            Evidence.rating <= 3,
            Evidence.review_date >= window_start,
            Evidence.review_date <= window_end,
            Evidence.summary_60.is_not(None),
            func.btrim(Evidence.summary_60) != "",
        )
    )
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    stmt = stmt.order_by(
        Evidence.rating.asc(), Evidence.review_date.desc(), Evidence.id.desc()
    ).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [
        HardEvidenceRow(
            id=int(r.id),
            product_id=int(r[1]),
            product_name=str(r[2]),
            rating=int(r.rating) if r.rating is not None else None,
            review_date=r.review_date,
            summary_60=str(r.summary_60),
            source_url=str(r.source_url),
        )
        for r in rows
    ]


async def list_new_theme_changes(
    session: AsyncSession,
    *,
    product_id: int,
    recent_start: date,
    recent_end: date,
    previous_start: date,
    previous_end: date,
    excluded_theme_code: str,
    limit: int,
) -> list[ThemeChangeRow]:
    """统计“前窗口 0 条、最近窗口 > 0 条”的主题，按最近条数降序、theme_id 升序。"""
    recent_expr = func.count(Evidence.id).filter(
        and_(
            Evidence.review_date >= recent_start,
            Evidence.review_date <= recent_end,
        )
    )
    previous_expr = func.count(Evidence.id).filter(
        and_(
            Evidence.review_date >= previous_start,
            Evidence.review_date <= previous_end,
        )
    )
    stmt = (
        select(
            Theme.id,
            Theme.name,
            recent_expr.label("recent_count"),
            previous_expr.label("previous_count"),
        )
        .select_from(Evidence)
        .join(Theme, Theme.id == Evidence.theme_id)
        .where(
            Evidence.product_id == product_id,
            Evidence.rating.is_not(None),
            Evidence.rating <= 3,
            Evidence.theme_id.is_not(None),
            Theme.code != excluded_theme_code,
        )
        .group_by(Theme.id, Theme.name)
        .having(recent_expr > 0, previous_expr == 0)
        .order_by(recent_expr.desc(), Theme.id.asc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        ThemeChangeRow(
            theme_id=int(r.id),
            theme_name=str(r.name),
            recent_count=int(r.recent_count),
            previous_count=int(r.previous_count),
        )
        for r in rows
    ]


async def list_structured_clusters(
    session: AsyncSession,
    *,
    category_id: int | None,
    theme_id: int | None,
    limit: int,
) -> list[PublicClusterRow]:
    """按品类/主题条件取已发布簇；两个条件都为空时返回空列表。"""
    if category_id is None and theme_id is None:
        return []
    stmt = _cluster_select().where(Cluster.status == "published")
    if category_id is not None:
        stmt = stmt.where(Cluster.category_id == category_id)
    if theme_id is not None:
        stmt = stmt.where(Cluster.theme_id == theme_id)
    stmt = stmt.order_by(*_CLUSTER_ORDER).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [_to_cluster_row(*row) for row in rows]


async def list_trgm_clusters(
    session: AsyncSession,
    *,
    query: str,
    threshold: float,
    limit: int,
) -> list[tuple[PublicClusterRow, float]]:
    """按标题三元组相似度取已发布簇，返回（簇, 相似度）。"""
    similarity = func.similarity(Cluster.title, query)
    stmt = (
        _cluster_select()
        .add_columns(similarity.label("similarity"))
        .where(Cluster.status == "published", similarity >= threshold)
        .order_by(
            similarity.desc(),
            Cluster.gap_score.desc().nulls_last(),
            Cluster.evidence_count.desc().nulls_last(),
            Cluster.id.asc(),
        )
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [(_to_cluster_row(*row[:5]), float(row[5])) for row in rows]


async def list_clusters_by_ids(
    session: AsyncSession, cluster_ids: list[int]
) -> list[PublicClusterRow]:
    """按 id 集合取已发布簇（未发布的不返回）。"""
    if not cluster_ids:
        return []
    stmt = _cluster_select().where(Cluster.status == "published", Cluster.id.in_(cluster_ids))
    rows = (await session.execute(stmt)).all()
    return [_to_cluster_row(*row) for row in rows]


async def list_vector_cluster_scores(
    session: AsyncSession,
    *,
    vector_text: str,
    top_evidence: int,
    limit: int,
) -> list[tuple[int, float]]:
    """向量补充召回：取与查询向量最近的证据并归并到已发布簇。"""
    sql = text(
        """
        WITH nearest AS (
            SELECT id, embedding <=> CAST(:vec AS vector) AS dist
            FROM evidence
            WHERE embedding IS NOT NULL
            ORDER BY embedding <=> CAST(:vec AS vector)
            LIMIT :top_evidence
        )
        SELECT ce.cluster_id, MAX(1 - n.dist)::double precision AS similarity
        FROM nearest n
        JOIN cluster_evidence ce ON ce.evidence_id = n.id
        JOIN cluster c ON c.id = ce.cluster_id AND c.status = 'published'
        GROUP BY ce.cluster_id
        ORDER BY similarity DESC, ce.cluster_id ASC
        LIMIT :limit
        """
    )
    rows = (
        await session.execute(
            sql,
            {"vec": vector_text, "top_evidence": top_evidence, "limit": limit},
        )
    ).all()
    return [(int(r.cluster_id), float(r.similarity)) for r in rows]


async def list_closest_clusters(
    session: AsyncSession,
    *,
    query: str,
    similarity_floor: float,
    limit: int,
) -> list[PublicClusterRow]:
    """最接近的若干个已发布簇：标题相似度达标优先，其后按缺口分等字段排序。"""
    similarity = func.similarity(Cluster.title, query)
    bucket = case((similarity >= similarity_floor, 0), else_=1)
    stmt = (
        _cluster_select()
        .where(Cluster.status == "published")
        .order_by(
            bucket.asc(),
            similarity.desc(),
            Cluster.gap_score.desc().nulls_last(),
            Cluster.evidence_count.desc().nulls_last(),
            Cluster.updated_at.desc(),
            Cluster.id.asc(),
        )
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [_to_cluster_row(*row) for row in rows]


async def get_explore_stats(session: AsyncSession, *, category_id: int) -> ExploreStatsRow:
    """统计品类已发布簇总数、最大缺口分与簇数最多的主题。"""
    totals_stmt = select(func.count(Cluster.id), func.max(Cluster.gap_score)).where(
        Cluster.status == "published", Cluster.category_id == category_id
    )
    totals = (await session.execute(totals_stmt)).first()
    cluster_count = int(totals[0]) if totals is not None and totals[0] is not None else 0
    top_gap = float(totals[1]) if totals is not None and totals[1] is not None else None

    top_theme_stmt = (
        select(
            Theme.name,
            func.count(Cluster.id).label("theme_cluster_count"),
            func.max(Cluster.gap_score).label("theme_max_gap"),
        )
        .join(Theme, Theme.id == Cluster.theme_id)
        .where(Cluster.status == "published", Cluster.category_id == category_id)
        .group_by(Theme.id, Theme.name)
        .order_by(
            func.count(Cluster.id).desc(),
            func.max(Cluster.gap_score).desc().nulls_last(),
            Theme.id.asc(),
        )
        .limit(1)
    )
    top_theme = (await session.execute(top_theme_stmt)).first()
    top_theme_name = str(top_theme.name) if top_theme is not None else None
    return ExploreStatsRow(
        cluster_count=cluster_count,
        top_theme_name=top_theme_name,
        top_gap_score=top_gap,
    )


async def get_feedback_by_key(
    session: AsyncSession,
    idempotency_key: str,
    *,
    target_type: str | None = None,
) -> Feedback | None:
    """按幂等键查已有反馈；给定反馈类型时只在该类型内查找。

    参数:
        session: 数据库会话。
        idempotency_key: 客户端幂等键。
        target_type: 反馈类型（如 search）；为 None 时不限类型。
    返回:
        命中的反馈行；没有则返回 None。
    """
    stmt = select(Feedback).where(Feedback.idempotency_key == idempotency_key)
    if target_type is not None:
        stmt = stmt.where(Feedback.target_type == target_type)
    return (await session.execute(stmt)).scalar_one_or_none()


def add_search_log(
    session: AsyncSession,
    *,
    query: str,
    intent: str,
    result_count: int,
) -> None:
    """向会话追加一条搜索日志（提交由调用方负责）。"""
    session.add(
        SearchLog(
            user_id=None,
            query=query,
            intent=intent,
            result_count=result_count,
            ip_hash=None,
        )
    )
