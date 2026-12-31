"""搜索三分支的只读查询与候选池写入（DR-034）。

- 只读取 `cluster.status='published'` 的公开簇；
- 最硬证据只取摘要与溯源列，不读取评论正文；
- 所有 SQL 走参数化查询。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import BigInteger, Integer, Numeric, and_, case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Category, Evidence, Product
from app.models.search import IntentTerm
from app.models.theme import Cluster, ClusterVersion, Theme
from app.models.users import Feedback, SearchLog
from app.repositories.clusters import PublicClusterRow


def _latest_version_subquery() -> Any:
    """每个簇最新发布版本号（关联子查询）。"""
    return (
        select(func.max(ClusterVersion.version))
        .where(ClusterVersion.cluster_id == Cluster.id)
        .correlate(Cluster)
        .scalar_subquery()
    )


def _category_id_expr() -> Any:
    return func.cast(ClusterVersion.snapshot["category_id"].astext, BigInteger)


def _theme_id_expr() -> Any:
    return func.cast(ClusterVersion.snapshot["theme_id"].astext, BigInteger)


def _title_expr() -> Any:
    return ClusterVersion.snapshot["title"].astext


def _gap_expr() -> Any:
    return func.cast(ClusterVersion.snapshot["gap_score"].astext, Numeric)


def _evidence_count_expr() -> Any:
    return func.cast(ClusterVersion.snapshot["evidence_count"].astext, Integer)


def _cluster_order() -> tuple[Any, ...]:
    return (
        _gap_expr().desc().nulls_last(),
        _evidence_count_expr().desc().nulls_last(),
        ClusterVersion.published_at.desc(),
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


def _to_cluster_row(row: Any) -> PublicClusterRow:
    """把“最新快照 + 分类/主题名称”行转换为公开卡片结构（不读工作列）。"""
    cluster_id, snapshot, theme_code, theme_name, category_code, category_name = row[:6]
    snap = snapshot if isinstance(snapshot, dict) else {}

    def _txt(value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    def _flt(value: object) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            return float(str(value))
        except (TypeError, ValueError):
            return None

    def _int(value: object) -> int:
        if value is None or isinstance(value, bool):
            return 0
        try:
            return int(str(value))
        except (TypeError, ValueError):
            return 0

    def _dt(value: object) -> date | None:
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                return None
        return None

    return PublicClusterRow(
        id=int(cluster_id),
        title=_txt(snap.get("title")) or "",
        one_liner=_txt(snap.get("one_liner")),
        theme_code=str(theme_code) if theme_code is not None else None,
        theme_name=str(theme_name) if theme_name is not None else None,
        category_code=str(category_code) if category_code is not None else None,
        category_name=str(category_name) if category_name is not None else None,
        gap_score=_flt(snap.get("gap_score")),
        trend=_txt(snap.get("trend")),
        signal_level=_txt(snap.get("signal_level")),
        evidence_count=_int(snap.get("evidence_count")),
        product_count=_int(snap.get("product_count")),
        coverage_start=_dt(snap.get("coverage_start")),
        coverage_end=_dt(snap.get("coverage_end")),
    )


def _cluster_select() -> Any:
    """已发布簇最新快照的公共选择列（名称按快照归属编号解析）。"""
    latest = _latest_version_subquery()
    return (
        select(
            Cluster.id,
            ClusterVersion.snapshot,
            Theme.code,
            Theme.name,
            Category.code,
            Category.name,
        )
        .join(
            ClusterVersion,
            and_(
                ClusterVersion.cluster_id == Cluster.id,
                ClusterVersion.version == latest,
            ),
        )
        .outerjoin(Theme, Theme.id == _theme_id_expr())
        .outerjoin(Category, Category.id == _category_id_expr())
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
    """按品类/主题条件取已发布簇（按最新快照字段）；两个条件都为空时返回空列表。"""
    if category_id is None and theme_id is None:
        return []
    stmt = _cluster_select().where(Cluster.status == "published")
    if category_id is not None:
        stmt = stmt.where(_category_id_expr() == category_id)
    if theme_id is not None:
        stmt = stmt.where(_theme_id_expr() == theme_id)
    stmt = stmt.order_by(*_cluster_order()).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [_to_cluster_row(row) for row in rows]


async def list_trgm_clusters(
    session: AsyncSession,
    *,
    query: str,
    threshold: float,
    limit: int,
) -> list[tuple[PublicClusterRow, float]]:
    """按快照标题三元组相似度取已发布簇，返回（簇, 相似度）。"""
    similarity = func.similarity(_title_expr(), query)
    stmt = (
        _cluster_select()
        .add_columns(similarity.label("similarity"))
        .where(Cluster.status == "published", similarity >= threshold)
        .order_by(similarity.desc(), *_cluster_order())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [(_to_cluster_row(row), float(row[6])) for row in rows]


async def list_clusters_by_ids(
    session: AsyncSession, cluster_ids: list[int]
) -> list[PublicClusterRow]:
    """按 id 集合取已发布簇（未发布/缺快照的不返回）。"""
    if not cluster_ids:
        return []
    stmt = _cluster_select().where(Cluster.status == "published", Cluster.id.in_(cluster_ids))
    rows = (await session.execute(stmt)).all()
    return [_to_cluster_row(row) for row in rows]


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
        ),
        latest AS (
            SELECT c.id AS cluster_id, cv.snapshot
            FROM cluster c
            JOIN LATERAL (
                SELECT snapshot FROM cluster_version
                WHERE cluster_id = c.id
                ORDER BY version DESC
                LIMIT 1
            ) cv ON TRUE
            WHERE c.status = 'published'
        )
        SELECT l.cluster_id, MAX(1 - n.dist)::double precision AS similarity
        FROM nearest n
        JOIN latest l ON (
            (l.snapshot ? 'evidence_ids'
             AND (l.snapshot->'evidence_ids') @> to_jsonb(n.id))
            OR (
                NOT (l.snapshot ? 'evidence_ids')
                AND EXISTS (
                    SELECT 1 FROM cluster_evidence ce
                    WHERE ce.cluster_id = l.cluster_id AND ce.evidence_id = n.id
                )
            )
        )
        GROUP BY l.cluster_id
        ORDER BY similarity DESC, l.cluster_id ASC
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
    """最接近的若干个已发布簇（按快照字段排序）。"""
    similarity = func.similarity(_title_expr(), query)
    bucket = case((similarity >= similarity_floor, 0), else_=1)
    stmt = (
        _cluster_select()
        .where(Cluster.status == "published")
        .order_by(bucket.asc(), similarity.desc(), *_cluster_order())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [_to_cluster_row(row) for row in rows]


async def get_explore_stats(session: AsyncSession, *, category_id: int) -> ExploreStatsRow:
    """统计品类已发布簇总数、最大缺口分与簇数最多的主题（均基于最新快照）。"""
    latest = _latest_version_subquery()
    base = select(Cluster.id, ClusterVersion.snapshot).join(
        ClusterVersion,
        and_(ClusterVersion.cluster_id == Cluster.id, ClusterVersion.version == latest),
    )
    totals_stmt = base.add_columns(_gap_expr().label("gap")).where(
        Cluster.status == "published", _category_id_expr() == category_id
    )
    totals = (await session.execute(totals_stmt)).all()
    cluster_count = len(totals)
    gaps = [float(row[2]) for row in totals if row[2] is not None]
    top_gap = max(gaps) if gaps else None

    theme_rows = (
        await session.execute(
            base.add_columns(_theme_id_expr().label("theme_id"), _gap_expr().label("gap")).where(
                Cluster.status == "published", _category_id_expr() == category_id
            )
        )
    ).all()
    theme_ids = {int(row[2]) for row in theme_rows if row[2] is not None}
    theme_names: dict[int, str] = {}
    if theme_ids:
        for row in (
            await session.execute(select(Theme.id, Theme.name).where(Theme.id.in_(theme_ids)))
        ).all():
            theme_names[int(row[0])] = str(row[1])
    theme_counts: dict[tuple[int, str], list[float]] = {}
    for row in theme_rows:
        if row[2] is None:
            continue
        tid = int(row[2])
        bucket = theme_counts.setdefault((tid, theme_names.get(tid, "")), [])
        bucket.append(float(row[3]) if row[3] is not None else float("-inf"))
    top_theme_name: str | None = None
    if theme_counts:
        best_key = sorted(
            theme_counts.items(),
            key=lambda item: (-len(item[1]), -max(item[1]), item[0][0]),
        )[0]
        top_theme_name = best_key[0][1] or None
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
