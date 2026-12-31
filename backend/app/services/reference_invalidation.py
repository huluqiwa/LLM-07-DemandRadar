"""搜索参考表缓存主动失效（DR-044 / TD-075）：后台改意图词表后告知所有 API 进程清缓存。

复用 Redis 频道 `demandradar:cache:invalidate` 的 `{scope:"reference"}` 消息：
- 发布端在后台保存意图词条成功后调用（失败只 warning，退化为 30s TTL）；
- 每个 API 进程 lifespan 启动 `reference_invalidation_loop` 订阅并清空参考表缓存。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from redis.asyncio import Redis

from app.api_config import ApiConfig, get_api_config
from app.config import get_settings
from app.services import public_search as search_service

logger = logging.getLogger("demand_radar.reference_invalidation")

_PUBLISH_TIMEOUT_SECONDS = 1.0
_ERROR_LOG_INTERVAL_SECONDS = 60.0


async def publish_reference_invalidation(
    *,
    redis_client: Any | None = None,
    config: ApiConfig | None = None,
) -> bool:
    """向失效频道发布 `{scope:"reference"}`；失败只 warning 返回 False。"""
    cfg = config or get_api_config()
    try:
        if redis_client is None:
            from app.services.public_clusters import get_redis_client

            client: Any = get_redis_client()
        else:
            client = redis_client
        async with asyncio.timeout(_PUBLISH_TIMEOUT_SECONDS):
            await client.publish(cfg.cache_invalidate_channel, json.dumps({"scope": "reference"}))
    except Exception as exc:  # noqa: BLE001 - 失败退化为 30s TTL，不阻断保存
        logger.warning("publish reference invalidation failed err=%s", type(exc).__name__)
        return False
    return True


async def reference_invalidation_loop() -> None:
    """API 进程后台订阅任务：断线重连，收到 reference 消息清空参考表缓存。"""
    settings = get_settings()
    cfg = get_api_config()
    channel = cfg.cache_invalidate_channel
    last_error_log = 0.0
    while True:
        client: Redis | None = None
        pubsub = None
        try:
            client = Redis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=5,
                socket_timeout=None,
                socket_keepalive=True,
                health_check_interval=15,
            )
            if client is None:
                raise RuntimeError("redis client unavailable")
            pubsub = client.pubsub()
            await pubsub.subscribe(channel)
            last_error_log = 0.0
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    payload = json.loads(str(message.get("data", "")))
                except (ValueError, TypeError):
                    continue
                if isinstance(payload, dict) and payload.get("scope") == "reference":
                    search_service.invalidate_reference_cache()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 订阅失败重连，不影响服务
            now = time.monotonic()
            if now - last_error_log >= _ERROR_LOG_INTERVAL_SECONDS:
                logger.warning("reference invalidation subscriber error err=%s", type(exc).__name__)
                last_error_log = now
            await asyncio.sleep(2.0)
        finally:
            try:
                if pubsub is not None:
                    await pubsub.aclose()
            except Exception:  # noqa: BLE001
                pass
            try:
                if client is not None:
                    await client.aclose()
            except Exception:  # noqa: BLE001
                pass
