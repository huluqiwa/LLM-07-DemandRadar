"""公开前台接口：榜单与最小元信息（只读、无登录态、不调用模型）。

契约对齐 design §5.1：
- `GET /api/clusters?sort=gap&page=1&size=20`
- `GET /api/meta`
错误由 main.py 的全局异常处理器统一为 `{code, message, trace_id}`。
"""

from __future__ import annotations

import logging
import re
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.api_config import ApiConfig, get_api_config
from app.db import get_session
from app.demand_probe_config import get_demand_probe_config
from app.embedding import Embedder
from app.rate_limit import resolve_client_address
from app.schemas.demand_probe import (
    DemandProbeItem,
    DemandProbeListResponse,
    DemandProbeRawExample,
    DemandProbeSource,
)
from app.schemas.public import (
    BIGINT_MAX,
    ClusterDetailResponse,
    ClusterEvidenceResponse,
    ClusterListResponse,
    MetaResponse,
    ProductProfileResponse,
    SearchCorrectionRequest,
    SearchCorrectionResponse,
    ThemeEvidenceResponse,
)
from app.schemas.tasks_admin import UpdateLogLatestResponse
from app.search_config import get_search_config
from app.services import demand_probe as demand_probe_service
from app.services import update_log as update_log_service
from app.services.public_cluster_detail import (
    ClusterNotFoundError,
    get_public_cluster_detail,
    get_public_cluster_evidence,
)
from app.services.public_clusters import (
    CacheClient,
    fetch_public_meta,
    get_public_clusters_page,
    get_redis_client,
)
from app.services.public_profile import (
    ProductNotFoundError,
    get_product_theme_evidence,
    get_public_product_profile,
)
from app.services.public_search import (
    CorrectionProductInactiveError,
    CorrectionProductNotFoundError,
    CorrectionRateLimitedError,
    InvalidSearchQueryError,
    count_search_results,
    create_search_correction,
    get_public_search,
    get_search_embedder,
    record_search_log,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["public"])


def get_cache_client() -> CacheClient:
    """FastAPI 依赖：提供榜单缓存客户端；测试可覆盖为 fake/故障 stub。"""
    return get_redis_client()


def get_public_config() -> ApiConfig:
    """FastAPI 依赖：读取公开接口配置。"""
    return get_api_config()


@router.get("/clusters", response_model=ClusterListResponse)
async def list_public_clusters(
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[Any, Depends(get_cache_client)],
    sort: Annotated[Literal["gap"], Query(description="排序口径，当前仅支持 gap")] = "gap",
    page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
    size: Annotated[int | None, Query(ge=1, description="每页条数，缺省取配置")] = None,
) -> ClusterListResponse:
    """返回首页榜单：仅已发布簇、按缺口分排序、带数据截止日。

    参数:
        session: 数据库会话。
        cache: Redis 缓存客户端。
        sort: 排序口径，当前仅 `gap`。
        page: 页码（≥1）。
        size: 每页条数；不传时用 `config/api.yaml` 的 `home_page_size`；不得大于配置上限。
    异常:
        HTTPException 422: `size` 超过配置的 `list_max_page_size`。
    """
    cfg = get_public_config()
    effective_size = cfg.home_page_size if size is None else size
    if effective_size > cfg.list_max_page_size:
        raise HTTPException(status_code=422, detail="每页条数超过上限")
    return await get_public_clusters_page(
        session,
        page=page,
        size=effective_size,
        redis_client=cache,
        config=cfg,
    )


@router.get("/meta", response_model=MetaResponse)
async def public_meta(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> MetaResponse:
    """返回数据截止日与已发布簇总数（最小口径，供页脚/后续页面复用）。"""
    return await fetch_public_meta(session)


@router.get("/update-log/latest", response_model=UpdateLogLatestResponse)
async def public_update_log_latest(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UpdateLogLatestResponse:
    """公开最新一条每日更新日志（后台与前台页脚读同一行；无记录返回 null）。"""
    item = await update_log_service.get_latest_update_log(session)
    return UpdateLogLatestResponse(item=item)


_POSITIVE_ID_PATTERN = re.compile(r"[1-9]\d{0,18}")


def _parse_theme_param(raw: str) -> int | Literal["unclassified"]:
    """校验主题下钻参数：仅接受正整数 theme_id（bigint 范围内）或 unclassified。"""
    if raw == "unclassified":
        return "unclassified"
    if _POSITIVE_ID_PATTERN.fullmatch(raw) and int(raw) <= BIGINT_MAX:
        return int(raw)
    raise HTTPException(status_code=422, detail="theme 参数不合法")


@router.get("/products/{product_id}/profile", response_model=ProductProfileResponse)
async def public_product_profile(
    product_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[Any, Depends(get_cache_client)],
) -> ProductProfileResponse:
    """返回竞品档案八块数据：快照 + SQL 明细，带单层 Redis 300s 缓存。

    异常:
        HTTPException 404: 产品不存在（统一错误体 `not_found`）。
    """
    cfg = get_public_config()
    try:
        return await get_public_product_profile(
            session,
            product_id=product_id,
            redis_client=cache,
            config=cfg,
        )
    except ProductNotFoundError as exc:
        raise HTTPException(status_code=404, detail="产品不存在") from exc


@router.get("/products/{product_id}/evidence", response_model=ThemeEvidenceResponse)
async def public_product_evidence(
    product_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    theme: Annotated[str, Query(description="theme_id 或 unclassified")],
    rating: Annotated[int | None, Query(ge=1, le=5, description="星级过滤，可空")] = None,
    page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
    size: Annotated[int | None, Query(ge=1, description="每页条数，缺省取配置")] = None,
) -> ThemeEvidenceResponse:
    """主题堆叠条下钻：按主题（或未归类）与星级返回证据摘要分页。

    异常:
        HTTPException 404: 产品不存在。
        HTTPException 422: theme/rating/page/size 参数不合法或 size 超上限。
    """
    cfg = get_public_config()
    parsed_theme = _parse_theme_param(theme)
    effective_size = cfg.profile_evidence_page_size if size is None else size
    if effective_size > cfg.profile_evidence_max_page_size:
        raise HTTPException(status_code=422, detail="每页条数超过上限")
    try:
        return await get_product_theme_evidence(
            session,
            product_id=product_id,
            theme=parsed_theme,
            rating=rating,
            page=page,
            size=effective_size,
            config=cfg,
        )
    except ProductNotFoundError as exc:
        raise HTTPException(status_code=404, detail="产品不存在") from exc


@router.get("/clusters/{cluster_id}", response_model=ClusterDetailResponse)
async def public_cluster_detail(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[Any, Depends(get_cache_client)],
) -> ClusterDetailResponse:
    """返回需求卡页公开数据：最新已发布快照头部、反证、角度提示与参照候选。

    异常:
        HTTPException 404: 草稿/归档/缺快照/不存在均返回统一 `not_found`。
    """
    cfg = get_public_config()
    try:
        return await get_public_cluster_detail(
            session,
            cluster_id=cluster_id,
            redis_client=cache,
            config=cfg,
        )
    except ClusterNotFoundError as exc:
        raise HTTPException(status_code=404, detail="需求簇不存在") from exc


@router.get("/clusters/{cluster_id}/evidence", response_model=ClusterEvidenceResponse)
async def public_cluster_evidence(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    rating: Annotated[int | None, Query(ge=1, le=5, description="星级过滤，可空")] = None,
    page: Annotated[int, Query(ge=1, description="页码，从 1 开始")] = 1,
    size: Annotated[int | None, Query(ge=1, description="每页条数，缺省取配置")] = None,
) -> ClusterEvidenceResponse:
    """按产品分组返回需求卡证据链条目与星级计数（不缓存、不返回评论正文）。

    异常:
        HTTPException 404: 簇不公开可见。
        HTTPException 422: rating/page/size 参数不合法或 size 超上限。
    """
    cfg = get_public_config()
    effective_size = cfg.cluster_evidence_page_size if size is None else size
    if effective_size > cfg.cluster_evidence_max_page_size:
        raise HTTPException(status_code=422, detail="每页条数超过上限")
    try:
        return await get_public_cluster_evidence(
            session,
            cluster_id=cluster_id,
            rating=rating,
            page=page,
            size=effective_size,
            config=cfg,
        )
    except ClusterNotFoundError as exc:
        raise HTTPException(status_code=404, detail="需求簇不存在") from exc


@router.get("/search", response_model=None)
async def public_search(
    q: Annotated[str, Query(min_length=1, max_length=100, description="查询词")],
    session: Annotated[AsyncSession, Depends(get_session)],
    embedder: Annotated[Embedder | None, Depends(get_search_embedder)],
    background_tasks: BackgroundTasks,
) -> Any:
    """搜索三分支入口：返回产品跳转、验证假设或宽泛探索结果。

    搜索日志交给响应之后的后台任务记（进程内缓冲、合并批量落库），不占用请求的连接与响应时间。

    参数:
        q: 查询词，归一化后 1~100 字符。
        session: 数据库会话。
        embedder: 查询向量客户端（可降级跳过）。
        background_tasks: FastAPI 后台任务，用于写搜索日志。
    异常:
        HTTPException 422: 查询词为空、超长或参数不合法。
    """
    try:
        response = await get_public_search(session, raw_query=q, embedder=embedder, write_log=False)
    except InvalidSearchQueryError as exc:
        raise HTTPException(status_code=422, detail="查询词不能为空或超过长度上限") from exc
    # 结果已算完，立即结束读事务把数据库连接还给连接池：后台日志任务（可能等别的请求落库）
    # 不再占着本请求的连接，否则并发下连接池会被“握着连接等写日志”的请求占满（压测实测死锁）。
    try:
        await session.rollback()
    except Exception as exc:  # noqa: BLE001 - 释放连接失败不影响已算好的响应
        logger.warning("search session release skipped: %s", type(exc).__name__)
    background_tasks.add_task(
        record_search_log,
        query=response.query[: get_search_config().max_query_chars],
        intent=response.intent,
        result_count=count_search_results(response),
    )
    return response


@router.post("/search/corrections", response_model=SearchCorrectionResponse)
async def public_search_correction(
    payload: SearchCorrectionRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[Any, Depends(get_cache_client)],
) -> SearchCorrectionResponse:
    """游客提交“这其实是某产品”纠错，写入候选池；同幂等键返回同一结果。

    参数:
        payload: 查询词、纠正为的产品 ID 与幂等键。
        request: 原始请求，只用来取连接对端地址与转发头。
        response: 用于写入 200（重放）或 201（新建）。
        session: 数据库会话。
        cache: Redis 客户端，用于防刷计数。
    异常:
        HTTPException 404: 产品不存在。
        HTTPException 422: 产品停用或请求参数不合法。
        HTTPException 429: 短时间提交次数过多。
    """
    try:
        outcome = await create_search_correction(
            session,
            payload,
            client_address=resolve_client_address(
                request.headers.get("x-forwarded-for"),
                request.client.host if request.client is not None else None,
                trusted_proxy_hops=get_search_config().correction_trusted_proxy_hops,
            ),
            redis_client=cache,
        )
    except InvalidSearchQueryError as exc:
        raise HTTPException(status_code=422, detail="请求参数不合法") from exc
    except CorrectionProductNotFoundError as exc:
        raise HTTPException(status_code=404, detail="产品不存在") from exc
    except CorrectionProductInactiveError as exc:
        raise HTTPException(status_code=422, detail="产品不可用") from exc
    except CorrectionRateLimitedError as exc:
        raise HTTPException(status_code=429, detail="提交过于频繁，请稍后再试") from exc
    response.status_code = 201 if outcome.created else 200
    return SearchCorrectionResponse(feedback_id=outcome.feedback_id, status=outcome.status)


@router.get("/demand-probes", response_model=DemandProbeListResponse)
async def list_demand_probes(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> Any:
    """公开需求探针 Top N：搜索意图覆盖，不是搜索量。"""
    response.headers["Cache-Control"] = "public, max-age=300"
    cfg = get_demand_probe_config()
    rows, updated = await demand_probe_service.list_demand_probes(
        session, limit=limit, window_days=cfg.window_days
    )
    related = await demand_probe_service.related_evidence_counts(
        session,
        [int(row.id) for row in rows],
        threshold=cfg.related_match_threshold,
    )
    total = await demand_probe_service.count_demand_probes(session, window_days=cfg.window_days)
    labels = {key: value.label for key, value in cfg.sources.items()}
    source_order = {key: index for index, key in enumerate(cfg.sources)}
    items = [
        DemandProbeItem(
            id=int(row.id),
            term=row.term,
            sources=[
                DemandProbeSource(
                    source=source,
                    label=labels.get(source, source),
                    best_rank=rank,
                )
                for source, rank in sorted(
                    (row.sources or {}).items(),
                    key=lambda item: (item[1], source_order.get(item[0], len(source_order))),
                )
            ],
            source_count=int(row.source_count),
            best_rank=int(row.best_rank),
            days_seen=int(row.days_seen),
            related_evidence_count=related.get(int(row.id), 0),
            raw_examples=[
                DemandProbeRawExample.model_validate(example)
                for example in (row.raw_examples or [])[:3]
            ],
            first_seen=row.first_seen,
            last_seen=row.last_seen,
        )
        for row in rows
    ]
    return DemandProbeListResponse(
        items=items,
        total=total,
        window_days=cfg.window_days,
        data_updated_at=updated,
    )
