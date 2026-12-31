"""搜索三分支服务（DR-034）：意图打分 → 分支聚合/召回 → 模板渲染 → 写搜索日志。

约束：
- 在线链路不调用模型；所有数字来自 SQL 聚合；
- 只返回已发布簇与公开证据摘要，不读取评论正文；
- 结论文案只从 `prompts/conclusion.md` 模板渲染；
- 在线查询向量只在候选不足 3 个时补一次，超时或异常跳过并记 warning。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import math
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session_factory
from app.embedding import DIMENSION, Embedder, EmbeddingClient
from app.models.users import Feedback
from app.rate_limit import window_allows
from app.repositories import public_search as repo
from app.repositories.clusters import PublicClusterRow, get_latest_review_date
from app.schemas.public import (
    ClusterListItem,
    SearchCategoryRef,
    SearchConclusion,
    SearchCorrectionRequest,
    SearchEvidenceItem,
    SearchExploreResponse,
    SearchLandscape,
    SearchProductOption,
    SearchProductRef,
    SearchProductResponse,
    SearchVerifyResponse,
)
from app.search_config import SearchConfig, get_search_config
from app.search_intent import (
    INTENT_EXPLORE,
    INTENT_PRODUCT,
    INTENT_VERIFY,
    CategoryCandidate,
    EvaluativeTerm,
    IntentEvaluation,
    ProductKey,
    ThemeKeyword,
    evaluate_intent,
    normalize_query,
)
from app.search_templates import (
    ConclusionTemplates,
    TemplateFieldMissing,
    get_conclusion_templates,
)
from app.search_terms import TERM_CATEGORY, TERM_EVALUATIVE

logger = logging.getLogger(__name__)

_embedder_client: EmbeddingClient | None = None
_embedder_key: tuple[str, float] | None = None


class InvalidSearchQueryError(ValueError):
    """查询词归一化后为空或超过长度上限。"""


class CorrectionProductNotFoundError(LookupError):
    """纠错指向的产品不存在。"""


class CorrectionProductInactiveError(ValueError):
    """纠错指向的产品已停用。"""


class CorrectionRateLimitedError(RuntimeError):
    """同一来源或全站在窗口内提交次数过多。"""


@dataclass(frozen=True, slots=True)
class CorrectionOutcome:
    """纠错提交结果；`created=False` 表示幂等命中已有记录。"""

    feedback_id: int
    status: str
    created: bool


@dataclass(slots=True)
class _ClusterCandidate:
    """召回候选及其命中来源。"""

    row: PublicClusterRow
    structured: bool = False
    trgm: float = 0.0
    vector: float = 0.0


def get_search_embedder() -> Embedder:
    """返回进程级查询嵌入客户端（超时与重试由搜索配置决定）。"""
    global _embedder_client, _embedder_key
    settings = get_settings()
    cfg = get_search_config()
    key = (settings.bge_m3_endpoint, cfg.embedding_timeout_ms / 1000.0)
    if _embedder_client is None or _embedder_key != key:
        _embedder_client = EmbeddingClient(
            endpoint=settings.bge_m3_endpoint,
            timeout_seconds=cfg.embedding_timeout_ms / 1000.0,
            max_retries=0,
            batch_size=1,
        )
        _embedder_key = key
    return _embedder_client


def _to_cluster_item(row: PublicClusterRow) -> ClusterListItem:
    """把只读簇行转为前端卡片结构。"""
    return ClusterListItem(
        id=row.id,
        title=row.title,
        one_liner=row.one_liner,
        theme_code=row.theme_code,
        theme_name=row.theme_name,
        category_code=row.category_code,
        category_name=row.category_name,
        gap_score=row.gap_score,
        trend=row.trend,  # type: ignore[arg-type]
        signal_level=row.signal_level,  # type: ignore[arg-type]
        evidence_count=row.evidence_count,
        product_count=row.product_count,
        coverage_start=row.coverage_start,
        coverage_end=row.coverage_end,
    )


def _fallback_text(templates: ConclusionTemplates) -> str:
    """取模板里的兜底文案。"""
    return templates.render("fallback").strip()


def _validate_query(raw_query: str, cfg: SearchConfig) -> str:
    """归一化并校验查询词长度；不合法抛 InvalidSearchQueryError。"""
    normalized = normalize_query(raw_query)
    if len(normalized) < cfg.min_query_chars or not normalized:
        raise InvalidSearchQueryError("query is empty")
    if len(normalized) > cfg.max_query_chars:
        raise InvalidSearchQueryError("query is too long")
    return normalized


@dataclass(frozen=True, slots=True)
class _ReferenceInputs:
    """意图打分与分支聚合需要的参考表快照（产品/品类/意图词/主题 + 数据截止日）。"""

    product_keys: list[ProductKey]
    category_candidates: list[CategoryCandidate]
    evaluative_terms: list[EvaluativeTerm]
    theme_keywords: list[ThemeKeyword]
    product_names: dict[int, str]
    categories_by_id: dict[int, repo.CategoryRow]
    themes_by_id: dict[int, repo.ThemeKeyRow]
    cutoff: date | None


#: 参考表的进程内缓存：(到期时刻 monotonic 秒, 快照)。每个进程一份，最长延迟 TTL 秒生效。
_reference_cache: tuple[float, _ReferenceInputs] | None = None
#: 参考表重建写锁（单飞：过期时同一进程只让一个请求查库重建，其余等它的结果）
_reference_lock: asyncio.Lock | None = None
_reference_lock_loop: asyncio.AbstractEventLoop | None = None
#: 参考表缓存代际：主动失效时递增；失效前在途的重建完成后不得把旧快照写回缓存。
_reference_generation: int = 0


def invalidate_reference_cache() -> None:
    """主动失效参考表缓存（后台改词表后调用/Redis 失效订阅回调）；在途旧重建不会回写。"""
    global _reference_cache, _reference_generation
    _reference_generation += 1
    _reference_cache = None


def reset_reference_cache() -> None:
    """清空参考表进程内缓存、计时与锁（仅供测试使用，非并发安全，生产不调用）。

    已知边界：单飞重建的等待锁没有超时，持有锁的请求若在数据库查询上长时间挂住，
    同进程的搜索请求会一起等待（登记 TD-076，去向往期 M4 评估 stale-while-revalidate）。
    """
    global _reference_cache, _reference_lock, _reference_lock_loop, _reference_generation
    _reference_cache = None
    _reference_lock = None
    _reference_lock_loop = None
    _reference_generation += 1


def _reference_lock_for_loop() -> asyncio.Lock:
    """取当前事件循环对应的重建锁（不同事件循环的锁不能混用）。"""
    global _reference_lock, _reference_lock_loop
    loop = asyncio.get_running_loop()
    if _reference_lock is None or _reference_lock_loop is not loop:
        _reference_lock = asyncio.Lock()
        _reference_lock_loop = loop
    return _reference_lock


async def _load_intent_inputs(session: AsyncSession) -> _ReferenceInputs:
    """读取产品、品类、词表、主题与数据截止日，组成意图打分所需结构。"""
    product_rows = await repo.list_products_for_matching(session)
    category_rows = await repo.list_categories(session)
    term_rows = await repo.list_enabled_intent_terms(session)
    theme_rows = await repo.list_themes_for_matching(session)
    cutoff = await get_latest_review_date(session)

    categories_by_id = {row.id: row for row in category_rows}
    themes_by_id = {row.id: row for row in theme_rows}

    product_keys: list[ProductKey] = []
    product_names: dict[int, str] = {}
    for product_row in product_rows:
        keys: list[str] = [product_row.name]
        if product_row.name_en:
            keys.append(product_row.name_en)
        if product_row.aliases:
            keys.extend(str(alias) for alias in product_row.aliases if str(alias).strip())
        product_keys.append(
            ProductKey(
                product_id=product_row.id,
                keys=tuple(keys),
                is_active=product_row.is_active,
                display_name=product_row.name,
            )
        )
        product_names[product_row.id] = product_row.name

    aliases_by_category: dict[int, list[str]] = {}
    evaluative_terms: list[EvaluativeTerm] = []
    for term_row in term_rows:
        if term_row.term_type == TERM_EVALUATIVE:
            evaluative_terms.append(EvaluativeTerm(term=term_row.term, weight=term_row.weight))
        elif term_row.term_type == TERM_CATEGORY:
            if term_row.category_id is not None and term_row.category_id in categories_by_id:
                aliases_by_category.setdefault(term_row.category_id, []).append(term_row.term)

    category_candidates: list[CategoryCandidate] = []
    for category_row in category_rows:
        names = [category_row.name, *aliases_by_category.get(category_row.id, [])]
        category_candidates.append(
            CategoryCandidate(
                category_id=category_row.id,
                names=tuple(names),
                code=category_row.code,
                display_name=category_row.name,
            )
        )

    theme_keywords: list[ThemeKeyword] = []
    for theme_row in theme_rows:
        keywords = tuple(str(item) for item in (theme_row.keywords or []) if str(item).strip())
        theme_keywords.append(
            ThemeKeyword(
                theme_id=theme_row.id,
                keywords=keywords,
                priority=theme_row.priority,
                code=theme_row.code,
                display_name=theme_row.name,
            )
        )

    return _ReferenceInputs(
        product_keys=product_keys,
        category_candidates=category_candidates,
        evaluative_terms=evaluative_terms,
        theme_keywords=theme_keywords,
        product_names=product_names,
        categories_by_id=categories_by_id,
        themes_by_id=themes_by_id,
        cutoff=cutoff,
    )


async def _reference_inputs(session: AsyncSession, cfg: SearchConfig) -> _ReferenceInputs:
    """取参考表快照：TTL 内走进程内缓存，过期或 TTL=0 时查库重建。

    重建是单飞的：缓存过期时同一进程里只让一个请求查库，其余并发请求等它的结果，
    避免 TTL 到期的瞬间几十个请求同时重建造成尖峰。

    参数:
        session: 数据库会话。
        cfg: 搜索配置（`reference_cache_ttl_seconds` 为 0 时不缓存）。
    返回:
        参考表快照。
    """
    global _reference_cache
    ttl = float(cfg.reference_cache_ttl_seconds)
    if ttl <= 0:
        return await _load_intent_inputs(session)
    cached = _reference_cache
    if cached is not None and time.monotonic() < cached[0]:
        return cached[1]
    async with _reference_lock_for_loop():
        # 拿到锁后复查：等锁期间别的请求可能已经把缓存重建好了
        cached = _reference_cache
        if cached is not None and time.monotonic() < cached[0]:
            return cached[1]
        generation = _reference_generation
        loaded = await _load_intent_inputs(session)
        if generation == _reference_generation:
            _reference_cache = (time.monotonic() + ttl, loaded)
        return loaded


async def _vector_recall(
    session: AsyncSession,
    *,
    query: str,
    cfg: SearchConfig,
    embedder: Embedder | None,
) -> list[tuple[PublicClusterRow, float]]:
    """可降级的向量补充召回；任何失败都返回空列表并记 warning。"""
    if embedder is None:
        return []
    timeout_seconds = cfg.embedding_timeout_ms / 1000.0
    # 等待嵌入服务（最长 500ms）期间不得占着数据库连接：先结束当前只读事务把连接还给连接池，
    # 否则 200 并发时连接池会被等待中的请求耗尽（M3 压测暴露）。
    try:
        await session.rollback()
    except Exception as exc:  # noqa: BLE001 - 释放连接失败不影响可降级召回
        logger.warning("search vector recall release skipped: %s", type(exc).__name__)
    try:
        vectors = await asyncio.wait_for(embedder.embed([query]), timeout=timeout_seconds)
    except Exception as exc:  # noqa: BLE001 - 外部嵌入依赖需降级
        logger.warning("search vector recall skipped: %s", type(exc).__name__)
        return []
    if not isinstance(vectors, list) or len(vectors) != 1:
        logger.warning("search vector recall skipped: invalid vector count")
        return []
    vector = vectors[0]
    if not isinstance(vector, list | tuple) or len(vector) != DIMENSION:
        logger.warning("search vector recall skipped: invalid vector dimension")
        return []
    try:
        floats = [float(value) for value in vector]
    except (TypeError, ValueError):
        logger.warning("search vector recall skipped: non numeric vector")
        return []
    if not all(math.isfinite(value) for value in floats):
        logger.warning("search vector recall skipped: non finite vector")
        return []

    vector_text = "[" + ",".join(f"{value:.8f}" for value in floats) + "]"
    try:
        pairs = await repo.list_vector_cluster_scores(
            session,
            vector_text=vector_text,
            top_evidence=cfg.vector_top_evidence,
            limit=cfg.top_k,
        )
    except Exception as exc:  # noqa: BLE001 - 向量查询失败不阻断主链路
        logger.warning("search vector recall skipped: %s", type(exc).__name__)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            logger.warning("search vector recall rollback failed")
        return []
    if not pairs:
        return []
    ids = [cluster_id for cluster_id, _ in pairs]
    rows = await repo.list_clusters_by_ids(session, ids)
    by_id = {row.id: row for row in rows}
    result: list[tuple[PublicClusterRow, float]] = []
    for cluster_id, similarity in pairs:
        row = by_id.get(cluster_id)
        if row is not None:
            result.append((row, similarity))
    return result


async def _recall_clusters(
    session: AsyncSession,
    *,
    query: str,
    category_id: int | None,
    theme_id: int | None,
    cfg: SearchConfig,
    embedder: Embedder | None,
) -> list[ClusterListItem]:
    """三路召回并集与规则排序，返回至多 `result_cluster_limit` 个已发布簇。"""
    structured_rows = await repo.list_structured_clusters(
        session,
        category_id=category_id,
        theme_id=theme_id,
        limit=cfg.top_k,
    )
    trgm_rows = await repo.list_trgm_clusters(
        session,
        query=query,
        threshold=cfg.trgm_threshold,
        limit=cfg.top_k,
    )

    merged: dict[int, _ClusterCandidate] = {}
    for row in structured_rows:
        merged[row.id] = _ClusterCandidate(row=row, structured=True)
    for row, similarity in trgm_rows:
        existing = merged.get(row.id)
        if existing is None:
            merged[row.id] = _ClusterCandidate(row=row, trgm=similarity)
        else:
            existing.trgm = max(existing.trgm, similarity)

    if len(merged) < 3:
        vector_rows = await _vector_recall(session, query=query, cfg=cfg, embedder=embedder)
        for row, similarity in vector_rows:
            existing = merged.get(row.id)
            if existing is None:
                merged[row.id] = _ClusterCandidate(row=row, vector=similarity)
            else:
                existing.vector = max(existing.vector, similarity)

    def _sort_key(item: _ClusterCandidate) -> tuple[Any, ...]:
        gap = item.row.gap_score
        return (
            0 if item.structured else 1,
            -item.trgm,
            -item.vector,
            1 if gap is None else 0,
            -(gap if gap is not None else 0.0),
            -item.row.evidence_count,
            item.row.id,
        )

    ordered = sorted(merged.values(), key=_sort_key)[: cfg.result_cluster_limit]
    return [_to_cluster_item(item.row) for item in ordered]


async def _closest_cluster_items(
    session: AsyncSession, *, query: str, cfg: SearchConfig
) -> list[ClusterListItem]:
    """低分兜底与降级时取最接近的已发布簇。"""
    rows = await repo.list_closest_clusters(
        session,
        query=query,
        similarity_floor=cfg.closest_trgm_floor,
        limit=cfg.fallback_cluster_limit,
    )
    return [_to_cluster_item(row) for row in rows]


async def _product_options(session: AsyncSession, cfg: SearchConfig) -> list[SearchProductOption]:
    """读取纠错下拉里的启用产品选项。"""
    rows = await repo.list_active_product_options(session, limit=cfg.product_option_limit)
    return [SearchProductOption(id=row.id, name=row.name) for row in rows]


async def _verify_fallback(
    session: AsyncSession,
    *,
    query: str,
    confidence: float,
    source: str,
    cutoff: date | None,
    cfg: SearchConfig,
    templates: ConclusionTemplates,
    low_score: bool,
) -> SearchVerifyResponse:
    """构造验证假设的兜底/降级响应。

    所有无证据兜底（低分、高分但窗口无聚合、长句无主题、缺字段等）都返回最接近的 3 个
    已发布簇，并统一提供“我要关注这类问题”与“这其实是某产品”纠错入口（AGENTS §2.1、
    design §4.8/§5.1）；只有 `intent_source` 区分低分 fallback 与高分 scored。
    """
    closest = await _closest_cluster_items(session, query=query, cfg=cfg)
    options = await _product_options(session, cfg)
    return SearchVerifyResponse(
        query=query,
        intent=INTENT_VERIFY,
        intent_confidence=confidence,
        intent_source="fallback" if low_score else "scored",
        data_cutoff=cutoff,
        conclusion=SearchConclusion(text=_fallback_text(templates), fallback=True),
        landscape=None,
        evidence=[],
        clusters=[],
        closest_clusters=closest,
        correction_enabled=True,
        product_options=options,
        watch_cta_enabled=True,
    )


async def _search_verify(
    session: AsyncSession,
    *,
    query: str,
    evaluation: IntentEvaluation,
    cutoff: date | None,
    cfg: SearchConfig,
    templates: ConclusionTemplates,
    embedder: Embedder | None,
    themes_by_id: dict[int, repo.ThemeKeyRow],
    categories_by_id: dict[int, repo.CategoryRow],
) -> SearchVerifyResponse:
    """验证假设分支：目标主题聚合 → 模板渲染 → 最硬证据 → 相关簇召回。"""
    low_score = evaluation.source == "fallback"
    if low_score or cutoff is None or evaluation.theme_id is None:
        return await _verify_fallback(
            session,
            query=query,
            confidence=evaluation.confidence,
            source=evaluation.source,
            cutoff=cutoff,
            cfg=cfg,
            templates=templates,
            low_score=low_score,
        )

    theme = themes_by_id.get(evaluation.theme_id)
    category = (
        categories_by_id.get(evaluation.category_id) if evaluation.category_id is not None else None
    )
    if theme is None or (evaluation.category_id is not None and category is None):
        return await _verify_fallback(
            session,
            query=query,
            confidence=evaluation.confidence,
            source="scored",
            cutoff=cutoff,
            cfg=cfg,
            templates=templates,
            low_score=False,
        )

    window_start = cutoff - timedelta(days=cfg.window_days - 1)
    product_counts = await repo.list_verify_product_counts(
        session,
        theme_id=theme.id,
        category_id=evaluation.category_id,
        window_start=window_start,
        window_end=cutoff,
    )
    category_product_count = await repo.count_active_products_in_category(
        session, evaluation.category_id
    )
    evidence_count = sum(row.evidence_count for row in product_counts)
    top_product = product_counts[0] if product_counts else None

    if (
        evidence_count <= 0
        or not product_counts
        or top_product is None
        or top_product.evidence_count <= 0
        or category_product_count <= 0
        or not theme.name.strip()
        or (category is not None and not category.name.strip())
        or not top_product.name.strip()
    ):
        return await _verify_fallback(
            session,
            query=query,
            confidence=evaluation.confidence,
            source="scored",
            cutoff=cutoff,
            cfg=cfg,
            templates=templates,
            low_score=False,
        )

    context: dict[str, Any] = {
        "category_name": category.name if category is not None else "",
        "theme_name": theme.name,
        "product_count": str(len(product_counts)),
        "evidence_count": str(evidence_count),
        "top_product": top_product.name,
        "top_product_evidence_count": str(top_product.evidence_count),
        "category_product_count": str(category_product_count),
    }
    conclusion_section = "verify_with_category" if category is not None else "verify_general"
    landscape_section = "landscape_with_category" if category is not None else "landscape_general"
    try:
        conclusion_text = templates.render(conclusion_section, context)
        landscape_text = templates.render(landscape_section, context).strip()
    except TemplateFieldMissing:
        return await _verify_fallback(
            session,
            query=query,
            confidence=evaluation.confidence,
            source="scored",
            cutoff=cutoff,
            cfg=cfg,
            templates=templates,
            low_score=False,
        )

    evidence_rows = await repo.list_hard_evidence(
        session,
        theme_id=theme.id,
        category_id=evaluation.category_id,
        window_start=window_start,
        window_end=cutoff,
        limit=cfg.hard_evidence_limit,
    )
    if not evidence_rows:
        return await _verify_fallback(
            session,
            query=query,
            confidence=evaluation.confidence,
            source="scored",
            cutoff=cutoff,
            cfg=cfg,
            templates=templates,
            low_score=False,
        )

    clusters = await _recall_clusters(
        session,
        query=query,
        category_id=evaluation.category_id,
        theme_id=theme.id,
        cfg=cfg,
        embedder=embedder,
    )
    evidence = [
        SearchEvidenceItem(
            id=row.id,
            product_id=row.product_id,
            product_name=row.product_name,
            rating=row.rating,
            review_date=row.review_date,
            summary_60=row.summary_60,
            source_url=row.source_url,
        )
        for row in evidence_rows
    ]
    return SearchVerifyResponse(
        query=query,
        intent=INTENT_VERIFY,
        intent_confidence=evaluation.confidence,
        intent_source="scored",
        data_cutoff=cutoff,
        conclusion=SearchConclusion(text=conclusion_text, fallback=False),
        landscape=SearchLandscape(text=landscape_text),
        evidence=evidence,
        clusters=clusters,
        closest_clusters=[],
        correction_enabled=False,
        product_options=[],
        watch_cta_enabled=False,
    )


async def _search_explore(
    session: AsyncSession,
    *,
    query: str,
    evaluation: IntentEvaluation,
    cutoff: date | None,
    cfg: SearchConfig,
    templates: ConclusionTemplates,
    categories_by_id: dict[int, repo.CategoryRow],
) -> SearchExploreResponse:
    """宽泛探索分支：品类 Top 3 已发布簇与赛道判断。"""
    category = (
        categories_by_id.get(evaluation.category_id) if evaluation.category_id is not None else None
    )

    async def _degraded() -> SearchExploreResponse:
        closest = await _closest_cluster_items(session, query=query, cfg=cfg)
        return SearchExploreResponse(
            query=query,
            intent=INTENT_EXPLORE,
            intent_confidence=evaluation.confidence,
            intent_source=evaluation.source if evaluation.source == "fallback" else "scored",  # type: ignore[arg-type]
            data_cutoff=cutoff,
            category=(
                SearchCategoryRef(id=category.id, code=category.code, name=category.name)
                if category is not None
                else None
            ),
            track_judgment=SearchConclusion(text=_fallback_text(templates), fallback=True),
            clusters=[],
            closest_clusters=closest,
        )

    if category is None:
        return await _degraded()

    cluster_rows = await repo.list_structured_clusters(
        session,
        category_id=category.id,
        theme_id=None,
        limit=cfg.explore_cluster_limit,
    )
    if not cluster_rows:
        return await _degraded()

    stats = await repo.get_explore_stats(session, category_id=category.id)
    if (
        stats.cluster_count <= 0
        or stats.top_gap_score is None
        or not stats.top_theme_name
        or not stats.top_theme_name.strip()
        or not category.name.strip()
    ):
        return await _degraded()

    context = {
        "category_name": category.name,
        "cluster_count": str(stats.cluster_count),
        "top_theme_name": stats.top_theme_name,
        "top_gap_score": f"{stats.top_gap_score:.2f}",
    }
    try:
        track_text = templates.render("explore_track", context).strip()
    except TemplateFieldMissing:
        return await _degraded()

    return SearchExploreResponse(
        query=query,
        intent=INTENT_EXPLORE,
        intent_confidence=evaluation.confidence,
        intent_source=evaluation.source if evaluation.source == "fallback" else "scored",  # type: ignore[arg-type]
        data_cutoff=cutoff,
        category=SearchCategoryRef(id=category.id, code=category.code, name=category.name),
        track_judgment=SearchConclusion(text=track_text, fallback=False),
        clusters=[_to_cluster_item(row) for row in cluster_rows],
        closest_clusters=[],
    )


def count_search_results(response: Any) -> int:
    """按响应类型计算写入搜索日志的结果数。"""
    if isinstance(response, SearchProductResponse):
        return 1
    if isinstance(response, SearchVerifyResponse):
        return len(response.evidence)
    if isinstance(response, SearchExploreResponse):
        return len(response.clusters)
    return 0


#: 搜索日志后台写入使用的会话工厂；测试可替换为测试库工厂。
_log_session_factory = get_session_factory


async def _write_search_log(
    session: AsyncSession, *, query: str, intent: str, result_count: int
) -> None:
    """尝试写入搜索日志；失败只记 warning，不阻断响应。"""
    try:
        repo.add_search_log(session, query=query, intent=intent, result_count=result_count)
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - 日志写入失败不得影响搜索
        logger.warning("search_log write skipped: %s", type(exc).__name__)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            logger.warning("search_log rollback failed")


# 搜索日志后台批量落库（Hotfix C）：这台机器单次提交约 10–40ms，逐条 INSERT+COMMIT
# 在高并发下会把连接池占满（压测实测等连接 5 秒超时）；改为进程内缓冲，满一批或距上次
# 落库超过间隔时由当次请求合并写一次，应用启动的后台定时任务按同一间隔把剩余缓冲落库
# （低流量下不依赖下一次搜索触发）。参数在 config/search.yaml 的 search_log_*，日志允许
# 极端情况下丢最后一小段（TD-074）。
_log_buffer: list[tuple[str, str, int]] = []
_log_last_flush = 0.0
_log_dropped = 0
_log_failed = 0
_log_flush_lock: asyncio.Lock | None = None
_log_flush_lock_loop: asyncio.AbstractEventLoop | None = None


def reset_search_log_buffer() -> None:
    """清空搜索日志内存缓冲、计时与锁（仅供测试使用，非并发安全，生产不调用）。"""
    global _log_last_flush, _log_dropped, _log_failed, _log_flush_lock, _log_flush_lock_loop
    _log_buffer.clear()
    _log_last_flush = 0.0
    _log_dropped = 0
    _log_failed = 0
    _log_flush_lock = None
    _log_flush_lock_loop = None


def _log_flush_lock_for_loop() -> asyncio.Lock:
    """取当前事件循环对应的写锁（不同事件循环的锁不能混用）。"""
    global _log_flush_lock, _log_flush_lock_loop
    loop = asyncio.get_running_loop()
    if _log_flush_lock is None or _log_flush_lock_loop is not loop:
        _log_flush_lock = asyncio.Lock()
        _log_flush_lock_loop = loop
    return _log_flush_lock


async def _flush_search_log_buffer(*, config: SearchConfig | None = None) -> int:
    """把缓冲里的搜索日志合成一次事务写库（每批最多 `search_log_flush_batch` 条）。

    独立会话，不占请求连接；失败只记 warning 并计入失败条数（本批丢弃、不重试），
    不阻断业务。`SET LOCAL synchronous_commit = off` 只作用于本事务（数据库异常重启时
    最后少量已提交日志的 WAL 可能未落盘，见 TD-074）。
    停机取消（`CancelledError`）发生在写库中途时，把本批放回缓冲队首后继续抛出，
    由停机收尾的强制 flush 再写一次（极端情况下可能与已提交批次重复少量日志）。
    返回本次取出的条数（0 表示没有待写日志）。
    """
    global _log_last_flush, _log_failed
    cfg = config or get_search_config()
    if not _log_buffer:
        return 0
    async with _log_flush_lock_for_loop():
        if not _log_buffer:
            return 0
        batch = _log_buffer[: cfg.search_log_flush_batch]
        del _log_buffer[: len(batch)]
        _log_last_flush = time.monotonic()
        try:
            async with _log_session_factory()() as session:
                # 日志允许异步落盘：不等 WAL 同步刷盘，避免慢盘把整批写入拖住
                await session.execute(text("SET LOCAL synchronous_commit = off"))
                for query, intent, result_count in batch:
                    repo.add_search_log(
                        session, query=query, intent=intent, result_count=result_count
                    )
                await session.commit()
        except asyncio.CancelledError:
            _log_buffer[:0] = batch
            raise
        except Exception as exc:  # noqa: BLE001 - 日志可丢，不阻断业务
            _log_failed += len(batch)
            logger.warning(
                "search_log batch write skipped: count=%d failed_total=%d err=%s",
                len(batch),
                _log_failed,
                type(exc).__name__,
            )
        return len(batch)


async def flush_search_log_buffer(*, config: SearchConfig | None = None) -> None:
    """把缓冲里的搜索日志全部落库（停机与测试用；每批最多 `search_log_flush_batch` 条）。"""
    cfg = config or get_search_config()
    while await _flush_search_log_buffer(config=cfg) > 0:
        pass


async def search_log_flush_loop(config: SearchConfig | None = None) -> None:
    """周期性把缓冲里剩余的搜索日志落库（应用启动时作为后台任务运行，停机时取消）。

    解决低流量下“最后一批日志只等下一次搜索才写”的问题：每次间隔检查，有缓冲就连续写
    若干批（每次最多 `search_log_flush_max_batches_per_tick` 批，每批 ≤ `search_log_flush_batch`
    条；极端积压分多个间隔清完），不依赖新请求触发。
    """
    cfg = config or get_search_config()
    interval = max(cfg.search_log_flush_interval_seconds, 0.01)
    while True:
        await asyncio.sleep(interval)
        for _ in range(cfg.search_log_flush_max_batches_per_tick):
            if await _flush_search_log_buffer(config=cfg) == 0:
                break


async def record_search_log(
    *,
    query: str,
    intent: str,
    result_count: int,
    config: SearchConfig | None = None,
) -> None:
    """后台记录一条搜索日志：先进内存缓冲，满批或超过间隔时合并写库。

    参数:
        query: 归一化后的查询词（已截断到配置上限）。
        intent: 意图分支。
        result_count: 结果数。
        config: 可选配置覆盖（测试用；默认读 `config/search.yaml`）。
    """
    global _log_dropped
    cfg = config or get_search_config()
    if len(_log_buffer) >= cfg.search_log_max_buffer:
        _log_dropped += 1
        if _log_dropped == 1 or _log_dropped % 1000 == 0:
            logger.warning("search_log buffer full: dropped_total=%d", _log_dropped)
        return
    _log_buffer.append((query, intent, result_count))
    now = time.monotonic()
    should_flush = (
        len(_log_buffer) >= cfg.search_log_flush_batch
        or now - _log_last_flush >= cfg.search_log_flush_interval_seconds
    )
    # 已有请求正在落库时不排队等锁（避免大量后台任务挤在同一把锁上）；
    # 缓冲留待下一次请求或后台定时任务写入
    if should_flush and not _log_flush_lock_for_loop().locked():
        await _flush_search_log_buffer(config=cfg)


async def get_public_search(
    session: AsyncSession,
    *,
    raw_query: str,
    config: SearchConfig | None = None,
    templates: ConclusionTemplates | None = None,
    embedder: Embedder | None = None,
    write_log: bool = True,
) -> SearchProductResponse | SearchVerifyResponse | SearchExploreResponse:
    """执行一次搜索并返回三种响应之一。

    参数:
        session: 数据库会话。
        raw_query: 原始查询文本。
        config: 可选配置覆盖（测试用）。
        templates: 可选模板覆盖（测试用）。
        embedder: 查询向量客户端；为 None 时跳过向量补充召回。
        write_log: 是否在本次调用内同步写搜索日志；路由层传 False 后由后台任务写。
    异常:
        InvalidSearchQueryError: 查询词为空或超过长度上限。
    """
    cfg = config or get_search_config()
    tpl = templates or get_conclusion_templates()
    query = _validate_query(raw_query, cfg)

    inputs = await _reference_inputs(session, cfg)
    evaluation = evaluate_intent(
        query,
        products=inputs.product_keys,
        categories=inputs.category_candidates,
        evaluative_terms=inputs.evaluative_terms,
        themes=inputs.theme_keywords,
        config=cfg,
    )
    cutoff = inputs.cutoff

    response: SearchProductResponse | SearchVerifyResponse | SearchExploreResponse
    if evaluation.intent == INTENT_PRODUCT and evaluation.product_id is not None:
        product_name = inputs.product_names.get(evaluation.product_id)
        if product_name is None:
            response = await _verify_fallback(
                session,
                query=query,
                confidence=evaluation.confidence,
                source="scored",
                cutoff=cutoff,
                cfg=cfg,
                templates=tpl,
                low_score=False,
            )
        else:
            response = SearchProductResponse(
                query=query,
                intent=INTENT_PRODUCT,
                intent_confidence=evaluation.confidence,
                intent_source="scored",
                data_cutoff=cutoff,
                product=SearchProductRef(id=evaluation.product_id, name=product_name),
                redirect_url=f"/product/{evaluation.product_id}?from=search",
            )
    elif evaluation.intent == INTENT_EXPLORE:
        response = await _search_explore(
            session,
            query=query,
            evaluation=evaluation,
            cutoff=cutoff,
            cfg=cfg,
            templates=tpl,
            categories_by_id=inputs.categories_by_id,
        )
    else:
        response = await _search_verify(
            session,
            query=query,
            evaluation=evaluation,
            cutoff=cutoff,
            cfg=cfg,
            templates=tpl,
            embedder=embedder,
            themes_by_id=inputs.themes_by_id,
            categories_by_id=inputs.categories_by_id,
        )

    if write_log:
        await _write_search_log(
            session,
            query=query[: cfg.max_query_chars],
            intent=response.intent,
            result_count=count_search_results(response),
        )
    return response


#: 纠错防刷的全站总闸计数键（始终生效）。
CORRECTION_GLOBAL_LIMIT_KEY = "demandradar:search:correction:global"
#: 按客户端闸的计数键前缀，后接客户端地址的 HMAC 哈希。
_CLIENT_LIMIT_KEY_PREFIX = "demandradar:search:correction:"


def _client_address_hash(client_address: str) -> str:
    """用项目密钥对客户端地址做 HMAC 哈希；哈希只用作计数键，不保存原文。"""
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, client_address.encode("utf-8"), hashlib.sha256).hexdigest()


#: 不能安全写入候选池的字符类别：控制字符，以及无法按 UTF-8 编码的孤立代理项。
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cs"})
#: 会改变整段文字显示方向的双向控制符（嵌入与隔离），可用来伪装候选池里的纠错内容。
_BIDI_CONTROL_CLASSES = frozenset({"LRE", "RLE", "PDF", "LRO", "RLO", "LRI", "RLI", "FSI", "PDI"})
#: Unicode 标签字符（不可见），可把隐写文本带进候选池；查询词与幂等键里没有正当用途。
_TAG_CHAR_RANGE = range(0xE0000, 0xE0080)


def _has_unsafe_chars(text: str) -> bool:
    """判断文本是否含不能安全入库或会伪装显示的字符。

    参数:
        text: 待检查文本（归一化后的查询词或幂等键原文）。
    返回:
        True 表示含控制字符、孤立代理项、双向控制符或标签字符。
    """
    return any(
        unicodedata.category(ch) in _UNSAFE_CATEGORIES
        or unicodedata.bidirectional(ch) in _BIDI_CONTROL_CLASSES
        or ord(ch) in _TAG_CHAR_RANGE
        for ch in text
    )


async def _enforce_correction_rate_limit(
    redis_client: Any | None, *, client_address: str, cfg: SearchConfig
) -> None:
    """游客纠错的两级防刷闸。

    开启按客户端闸时先判它：单个来源超限的请求不占用全站额度，避免一个人把全站总闸抽干。
    全站总闸始终生效，兜住候选池被刷的上限；按客户端闸只在配置开启且拿得到客户端
    地址时生效（当前部署没有可信反向代理，默认关闭，避免所有人共用一个桶）。
    缓存故障时两道闸都放行。被拒时由计数闸在每个窗口的第一次拒绝记一条只含闸门名的告警。

    参数:
        redis_client: Redis 客户端；为空表示不做计数（测试或无缓存部署）。
        client_address: 解析出的客户端地址原文，仅用于内存中计算哈希。
        cfg: 搜索配置。
    异常:
        CorrectionRateLimitedError: 任一道闸在窗口内超限。
    """
    if redis_client is None:
        return
    gates: list[tuple[str, str, int, int]] = []
    if cfg.correction_per_client_enabled and client_address:
        gates.append(
            (
                "client",
                _CLIENT_LIMIT_KEY_PREFIX + _client_address_hash(client_address),
                cfg.correction_rate_limit,
                cfg.correction_rate_window_seconds,
            )
        )
    gates.append(
        (
            "global",
            CORRECTION_GLOBAL_LIMIT_KEY,
            cfg.correction_global_limit,
            cfg.correction_global_window_seconds,
        )
    )
    for gate, key, limit, window_seconds in gates:
        if not await window_allows(
            redis_client, key=key, limit=limit, window_seconds=window_seconds, gate=gate
        ):
            raise CorrectionRateLimitedError("too many correction requests")


async def create_search_correction(
    session: AsyncSession,
    payload: SearchCorrectionRequest,
    *,
    client_address: str,
    redis_client: Any | None = None,
    config: SearchConfig | None = None,
) -> CorrectionOutcome:
    """记录一次游客搜索纠错；同一幂等键返回原记录，且重复提交不消耗防刷额度。

    参数:
        session: 数据库会话。
        payload: 已通过长度校验的请求体。
        client_address: 解析出的客户端地址原文，仅用于内存中计算哈希。
        redis_client: 用于防刷计数的 Redis 客户端；可空。
        config: 可选配置覆盖（测试用）。
    异常:
        InvalidSearchQueryError: 归一化后查询词不合法，或幂等键已被别种反馈占用。
        CorrectionProductNotFoundError: 产品不存在。
        CorrectionProductInactiveError: 产品已停用。
        CorrectionRateLimitedError: 窗口内提交次数过多。
    """
    cfg = config or get_search_config()
    normalized = _validate_query(payload.query, cfg)
    if _has_unsafe_chars(normalized):
        raise InvalidSearchQueryError("query contains unsafe characters")
    key = payload.idempotency_key.strip()
    if not 8 <= len(key) <= 64 or _has_unsafe_chars(key):
        raise InvalidSearchQueryError("invalid idempotency key")

    existing = await repo.get_feedback_by_key(session, key, target_type="search")
    if existing is not None:
        return CorrectionOutcome(
            feedback_id=int(existing.id), status=str(existing.status), created=False
        )

    # 先过防刷闸再查产品：无效的产品编号同样计入次数，不能借它绕过计数。
    await _enforce_correction_rate_limit(redis_client, client_address=client_address, cfg=cfg)

    product = await repo.get_product_brief(session, payload.product_id)
    if product is None:
        raise CorrectionProductNotFoundError(payload.product_id)
    if not product.is_active:
        raise CorrectionProductInactiveError(payload.product_id)

    content = (f"搜索纠错：搜索词「{normalized}」→ 产品「{product.name}」(ID {product.id})")[
        : cfg.correction_content_max_chars
    ]
    feedback = Feedback(
        user_id=None,
        target_type="search",
        target_id=product.id,
        content=content,
        idempotency_key=key,
        status="pending",
    )
    session.add(feedback)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        existing = await repo.get_feedback_by_key(session, key, target_type="search")
        if existing is not None:
            return CorrectionOutcome(
                feedback_id=int(existing.id), status=str(existing.status), created=False
            )
        # 幂等键在全表唯一：被别种反馈占用时不串号返回，按请求不合法处理。
        raise InvalidSearchQueryError("idempotency key is taken by another feedback type") from exc
    except Exception:
        await session.rollback()
        raise
    return CorrectionOutcome(
        feedback_id=int(feedback.id), status=str(feedback.status), created=True
    )
