"""公开前台榜单服务：已发布簇分页、数据截止日与 Redis 缓存。

边界：
- 在线链路绝不调用模型；所有数字与排序走 SQL。
- Redis 只做榜单 JSON 的 300s 缓存；Redis 连接/超时/坏数据均降级直查数据库，
  不把缓存故障抛给前台（AGENTS §3.5）。
- 前台只读 `status='published'`，草稿与归档永不返回。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Protocol, cast

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api_config import ApiConfig, get_api_config
from app.config import get_settings
from app.repositories.clusters import (
    count_published_clusters,
    get_latest_review_date,
    list_published_clusters_page,
)
from app.schemas.public import ClusterListItem, ClusterListResponse, MetaResponse

logger = logging.getLogger(__name__)

#: 默认哨兵：未显式传 redis_client 时使用进程级 Redis 客户端。
_DEFAULT_REDIS = object()

_redis_client: Any | None = None
_redis_url: str | None = None


class CacheClient(Protocol):
    """缓存客户端最小协议（redis.asyncio.Redis 与测试 fake 均满足）。"""

    async def get(self, key: str) -> Any:
        """读取字符串 key。"""
        ...

    async def setex(self, key: str, ttl: int, value: str) -> Any:
        """写入带 TTL 的字符串 key。"""
        ...


def get_redis_client() -> CacheClient:
    """返回进程级 Redis 异步客户端（连接池复用；配置变化时重建）。"""
    global _redis_client, _redis_url
    settings = get_settings()
    if _redis_client is None or _redis_url != settings.redis_url:
        cfg = get_api_config()
        client = Redis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=cfg.redis_timeout_seconds,
            socket_timeout=cfg.redis_timeout_seconds,
        )
        _redis_client = client
        _redis_url = settings.redis_url
    return cast(CacheClient, _redis_client)


def build_cache_key(page: int, size: int, config: ApiConfig) -> str:
    """生成榜单缓存 key：不同 page/size 互不串数据，前缀可配置以便失效。"""
    return f"{config.cache_key_prefix}:gap:{page}:{size}"


async def fetch_public_clusters_page(
    session: AsyncSession, *, page: int, size: int
) -> ClusterListResponse:
    """直接从数据库组装一页已发布簇（不经过缓存）。"""
    rows = await list_published_clusters_page(session, limit=size, offset=(page - 1) * size)
    total = await count_published_clusters(session)
    data_cutoff = await get_latest_review_date(session)
    items = [ClusterListItem.model_validate(row) for row in rows]
    total_pages = (total + size - 1) // size if total else 0
    return ClusterListResponse(
        items=items,
        page=page,
        size=size,
        total=total,
        total_pages=total_pages,
        sort="gap",
        data_cutoff=data_cutoff,
    )


async def get_public_clusters_page(
    session: AsyncSession,
    *,
    page: int,
    size: int,
    redis_client: CacheClient | None | object = _DEFAULT_REDIS,
    config: ApiConfig | None = None,
) -> ClusterListResponse:
    """带 Redis 缓存的榜单查询。

    参数:
        session: 异步数据库会话。
        page: 页码（≥1，调用方校验）。
        size: 每页条数（调用方校验上限）。
        redis_client: 缓存客户端；默认用进程级 Redis；显式传 None 跳过缓存；
            测试可传 fake 或故障 stub。
        config: 显式配置（测试用）；默认读 `config/api.yaml`。
    异常:
        数据库查询异常向上抛（由全局异常处理器转统一 500）。
    """
    cfg = config or get_api_config()
    client = _resolve_cache_client(redis_client)
    cache_key = build_cache_key(page, size, cfg)

    if client is not None:
        try:
            cached = await asyncio.wait_for(
                client.get(cache_key), timeout=cfg.redis_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - 缓存任何故障都必须降级
            logger.warning("public clusters cache read failed: %s", type(exc).__name__)
        else:
            if cached:
                try:
                    return ClusterListResponse.model_validate_json(cached)
                except ValueError:
                    logger.warning("public clusters cached payload invalid, refetching")

    page_data = await fetch_public_clusters_page(session, page=page, size=size)

    if client is not None:
        try:
            await asyncio.wait_for(
                client.setex(cache_key, cfg.list_cache_ttl_seconds, page_data.model_dump_json()),
                timeout=cfg.redis_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - 缓存写失败不影响本次返回
            logger.warning("public clusters cache write failed: %s", type(exc).__name__)

    return page_data


async def fetch_public_meta(session: AsyncSession) -> MetaResponse:
    """直接查库返回数据截止日与已发布簇数（不缓存，保证管理侧口径实时）。"""
    data_cutoff = await get_latest_review_date(session)
    total = await count_published_clusters(session)
    return MetaResponse(data_cutoff=data_cutoff, published_cluster_count=total)


def _resolve_cache_client(redis_client: CacheClient | None | object) -> CacheClient | None:
    """区分“未传（用默认客户端）”与“显式传 None（不用缓存）”。"""
    if redis_client is _DEFAULT_REDIS:
        return get_redis_client()
    return cast(CacheClient | None, redis_client)
