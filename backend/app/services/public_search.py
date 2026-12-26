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
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.embedding import DIMENSION, Embedder, EmbeddingClient
from app.models.users import Feedback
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
    compact_query,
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
    """同一 IP 哈希在窗口内提交次数过多。"""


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


async def _load_intent_inputs(
    session: AsyncSession,
) -> tuple[
    list[ProductKey],
    list[CategoryCandidate],
    list[EvaluativeTerm],
    list[ThemeKeyword],
    dict[int, str],
    dict[int, repo.CategoryRow],
    dict[int, repo.ThemeKeyRow],
]:
    """读取产品、品类、词表与主题，组成意图打分所需结构。"""
    product_rows = await repo.list_products_for_matching(session)
    category_rows = await repo.list_categories(session)
    term_rows = await repo.list_enabled_intent_terms(session)
    theme_rows = await repo.list_themes_for_matching(session)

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

    return (
        product_keys,
        category_candidates,
        evaluative_terms,
        theme_keywords,
        product_names,
        categories_by_id,
        themes_by_id,
    )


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
    """构造验证假设的兜底/降级响应。"""
    closest = await _closest_cluster_items(session, query=query, cfg=cfg)
    options: list[SearchProductOption] = []
    if low_score:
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
        correction_enabled=low_score,
        product_options=options,
        watch_cta_enabled=low_score,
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


def _result_count(response: Any) -> int:
    """按响应类型计算写入搜索日志的结果数。"""
    if isinstance(response, SearchProductResponse):
        return 1
    if isinstance(response, SearchVerifyResponse):
        return len(response.evidence)
    if isinstance(response, SearchExploreResponse):
        return len(response.clusters)
    return 0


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


async def get_public_search(
    session: AsyncSession,
    *,
    raw_query: str,
    config: SearchConfig | None = None,
    templates: ConclusionTemplates | None = None,
    embedder: Embedder | None = None,
) -> SearchProductResponse | SearchVerifyResponse | SearchExploreResponse:
    """执行一次搜索并返回三种响应之一。

    参数:
        session: 数据库会话。
        raw_query: 原始查询文本。
        config: 可选配置覆盖（测试用）。
        templates: 可选模板覆盖（测试用）。
        embedder: 查询向量客户端；为 None 时跳过向量补充召回。
    异常:
        InvalidSearchQueryError: 查询词为空或超过长度上限。
    """
    cfg = config or get_search_config()
    tpl = templates or get_conclusion_templates()
    query = _validate_query(raw_query, cfg)

    (
        product_keys,
        category_candidates,
        evaluative_terms,
        theme_keywords,
        product_names,
        categories_by_id,
        themes_by_id,
    ) = await _load_intent_inputs(session)

    evaluation = evaluate_intent(
        query,
        products=product_keys,
        categories=category_candidates,
        evaluative_terms=evaluative_terms,
        themes=theme_keywords,
        config=cfg,
    )
    cutoff = await get_latest_review_date(session)

    response: SearchProductResponse | SearchVerifyResponse | SearchExploreResponse
    if evaluation.intent == INTENT_PRODUCT and evaluation.product_id is not None:
        product_name = product_names.get(evaluation.product_id)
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
            categories_by_id=categories_by_id,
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
            themes_by_id=themes_by_id,
            categories_by_id=categories_by_id,
        )

    await _write_search_log(
        session,
        query=query[: cfg.max_query_chars],
        intent=response.intent,
        result_count=_result_count(response),
    )
    return response


def _client_ip_hash(client_ip: str) -> str:
    """用项目密钥对客户端 IP 做 HMAC 哈希，不保存原文。"""
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, client_ip.encode("utf-8"), hashlib.sha256).hexdigest()


async def _enforce_correction_rate_limit(
    redis_client: Any | None, *, client_ip: str, cfg: SearchConfig
) -> None:
    """按 IP 哈希做窗口计数限流；缓存故障降级放行并记 warning。"""
    if redis_client is None:
        return
    key = "demandradar:search:correction:" + _client_ip_hash(client_ip)
    try:
        count = await redis_client.incr(key)
        if int(count) == 1:
            await redis_client.expire(key, cfg.correction_rate_window_seconds)
    except Exception as exc:  # noqa: BLE001 - 缓存故障不影响提交
        logger.warning("search correction rate limiter degraded: %s", type(exc).__name__)
        return
    if int(count) > cfg.correction_rate_limit:
        raise CorrectionRateLimitedError("too many correction requests")


async def create_search_correction(
    session: AsyncSession,
    payload: SearchCorrectionRequest,
    *,
    client_ip: str,
    redis_client: Any | None = None,
    config: SearchConfig | None = None,
) -> CorrectionOutcome:
    """记录一次游客搜索纠错；同一幂等键返回原记录。

    参数:
        session: 数据库会话。
        payload: 已通过长度校验的请求体。
        client_ip: 客户端 IP 原文，仅用于内存中计算 HMAC 哈希。
        redis_client: 用于窗口限流的 Redis 客户端；可空。
        config: 可选配置覆盖（测试用）。
    异常:
        InvalidSearchQueryError: 归一化后查询词不合法。
        CorrectionProductNotFoundError: 产品不存在。
        CorrectionProductInactiveError: 产品已停用。
        CorrectionRateLimitedError: 窗口内提交次数过多。
    """
    cfg = config or get_search_config()
    normalized = _validate_query(payload.query, cfg)
    key = payload.idempotency_key.strip()
    if not 8 <= len(key) <= 64:
        raise InvalidSearchQueryError("invalid idempotency key")

    existing = await repo.get_feedback_by_key(session, key)
    if existing is not None:
        return CorrectionOutcome(
            feedback_id=int(existing.id), status=str(existing.status), created=False
        )

    product = await repo.get_product_brief(session, payload.product_id)
    if product is None:
        raise CorrectionProductNotFoundError(payload.product_id)
    if not product.is_active:
        raise CorrectionProductInactiveError(payload.product_id)

    await _enforce_correction_rate_limit(redis_client, client_ip=client_ip, cfg=cfg)

    content = (f"搜索纠错：搜索词「{normalized}」→ 产品「{product.name}」(ID {product.id})")[:500]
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
    except IntegrityError:
        await session.rollback()
        existing = await repo.get_feedback_by_key(session, key)
        if existing is not None:
            return CorrectionOutcome(
                feedback_id=int(existing.id), status=str(existing.status), created=False
            )
        raise
    except Exception:
        await session.rollback()
        raise
    return CorrectionOutcome(
        feedback_id=int(feedback.id), status=str(feedback.status), created=True
    )


def is_query_short(query: str) -> bool:
    """判断紧凑查询是否短于两字（供测试与内部辅助）。"""
    return len(compact_query(query)) < 2
