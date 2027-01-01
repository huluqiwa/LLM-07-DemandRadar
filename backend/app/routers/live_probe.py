"""DR-050 实时联想路由：登录、限流、缓存、熔断，不写库。"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response
from app.live_probe_config import get_live_probe_config
from app.models.users import AppUser
from app.rate_limit import window_allows
from app.schemas.live_probe import LiveProbeResponse
from app.services.live_probe import (
    LiveProbeInputError,
    build_live_sources,
    probe_live,
    validate_live_query,
)
from app.services.public_clusters import get_redis_client

router = APIRouter(prefix="/live-probe", tags=["search"])


def get_cache_client() -> Any:
    """Redis 依赖：测试可覆盖；故障时缓存/限流跳过。"""
    return get_redis_client()


def _cache_key(normalized: str) -> str:
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"liveprobe:cache:{digest}"


@router.get("", response_model=LiveProbeResponse)
async def live_probe(
    request: Request,
    q: Annotated[str, Query(min_length=1, max_length=100)],
    user: Annotated[AppUser, Depends(require_active_user)],
    cache: Annotated[Any, Depends(get_cache_client)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """实时查公开联想；失败/熔断返回 degraded，不把裸错抛给页面。"""
    _ = session  # 依赖保持请求生命周期/测试接线一致，本接口不写库。
    cfg = get_live_probe_config()
    if not cfg.enabled:
        return error_response(request, 503, "live_probe_disabled", "实时联想暂未开放")
    try:
        query, normalized = validate_live_query(q, cfg)
    except LiveProbeInputError as exc:
        return error_response(request, 422, "invalid_query", str(exc))

    circuit_key = "liveprobe:circuit"
    cache_key = _cache_key(normalized)
    try:
        if await cache.get(circuit_key) is not None:
            return LiveProbeResponse(query=query, sources=[], degraded=True)
        cached = await cache.get(cache_key)
        if cached is not None:
            parsed = LiveProbeResponse.model_validate(json.loads(cached))
            parsed.cached = True
            return parsed
    except Exception:  # noqa: BLE001 - Redis 故障不阻断实时请求
        pass

    user_id = int(user.id)
    minute_ok = await window_allows(
        cache,
        key=f"liveprobe:min:{user_id}",
        limit=cfg.rate_limit_per_minute,
        window_seconds=60,
        gate="live_probe_minute",
    )
    hour_ok = await window_allows(
        cache,
        key=f"liveprobe:hour:{user_id}",
        limit=cfg.rate_limit_per_hour,
        window_seconds=3600,
        gate="live_probe_hour",
    )
    if not minute_ok or not hour_ok:
        return error_response(
            request, 429, "live_probe_rate_limited", "实时联想操作过于频繁，请稍后再试"
        )

    async with httpx.AsyncClient(timeout=cfg.per_source_timeout_seconds) as client:
        result = await probe_live(build_live_sources(cfg), client=client, query=query, config=cfg)
    if result.blocked:
        try:
            await cache.setex(circuit_key, cfg.circuit_breaker_seconds, "1")
        except Exception:  # noqa: BLE001
            pass
    response = LiveProbeResponse(
        query=result.query,
        sources=result.sources,  # type: ignore[arg-type]
        degraded=result.degraded,
        blocked=result.blocked,
    )
    if result.sources:
        try:
            await cache.setex(cache_key, cfg.cache_ttl_seconds, response.model_dump_json())
        except Exception:  # noqa: BLE001
            pass
    return response
