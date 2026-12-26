"""公开前台接口：榜单与最小元信息（只读、无登录态、不调用模型）。

契约对齐 design §5.1：
- `GET /api/clusters?sort=gap&page=1&size=20`
- `GET /api/meta`
错误由 main.py 的全局异常处理器统一为 `{code, message, trace_id}`。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api_config import ApiConfig, get_api_config
from app.db import get_session
from app.schemas.public import ClusterListResponse, MetaResponse
from app.services.public_clusters import (
    CacheClient,
    fetch_public_meta,
    get_public_clusters_page,
    get_redis_client,
)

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
