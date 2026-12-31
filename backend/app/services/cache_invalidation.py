"""发布类操作后的公共缓存失效（DR-043 / TD-050）。

两步：
1. 删除后端 Redis 的公共缓存 key（榜单所有分页、档案、需求卡详情前缀）；
2. 向配置频道 PUBLISH 失效消息，前端各 Node worker 订阅后清空进程内 HTML/SSR 缓存。

失败只记 warning，不阻断管理操作；Redis 不可用时退化为自然 TTL（300s）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app.api_config import ApiConfig, get_api_config

logger = logging.getLogger("demand_radar.cache_invalidation")

_INVALIDATION_TIMEOUT_SECONDS = 2.0


async def _delete_prefix(client: Any, prefix: str) -> int:
    """扫描并删除某前缀的全部 key，返回删除数量。"""
    keys: list[str] = []
    async for key in client.scan_iter(match=f"{prefix}:*", count=200):
        keys.append(str(key))
    if not keys:
        return 0
    return int(await client.delete(*keys) or 0)


async def invalidate_public_caches(
    *,
    reason: str,
    cluster_id: int | None = None,
    redis_client: Any | None = None,
    config: ApiConfig | None = None,
) -> bool:
    """失效全部公共缓存并广播给前端 worker；成功返回 True，任何 Redis 异常只记 warning。

    参数:
        reason: 触发原因（publish/republish/unpublish/archive/merge/split）。
        cluster_id: 相关簇编号（可空，用于日志与广播消息）。
        redis_client: 显式 Redis 客户端（测试用）；默认用进程级客户端。
        config: 可选配置覆盖（测试用）。
    """
    cfg = config or get_api_config()
    try:
        if redis_client is None:
            from app.services.public_clusters import get_redis_client

            client: Any = get_redis_client()
        else:
            client = redis_client
    except Exception as exc:  # noqa: BLE001 - 缓存失效失败不阻断管理操作
        logger.warning("invalidate public caches: client unavailable err=%s", type(exc).__name__)
        return False

    prefixes = (cfg.cache_key_prefix, cfg.profile_cache_prefix, cfg.cluster_cache_prefix)
    payload = json.dumps(
        {"scope": "public", "reason": reason, "cluster_id": cluster_id},
        ensure_ascii=False,
    )
    try:
        async with asyncio.timeout(_INVALIDATION_TIMEOUT_SECONDS):
            for prefix in prefixes:
                await _delete_prefix(client, prefix)
            await client.publish(cfg.cache_invalidate_channel, payload)
    except Exception as exc:  # noqa: BLE001 - 失败降级 TTL，不阻断业务
        logger.warning(
            "invalidate public caches failed reason=%s err=%s", reason, type(exc).__name__
        )
        return False
    return True
