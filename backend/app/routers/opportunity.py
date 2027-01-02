"""DR-052 机会简报公开接口：只读已发布簇的决策页数据。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.opportunity_config import get_opportunity_config
from app.schemas.opportunity import OpportunityBriefResponse
from app.schemas.public import BIGINT_MAX
from app.services.opportunity_brief import (
    OpportunityDisabledError,
    get_opportunity_brief,
)
from app.services.public_cluster_detail import ClusterNotFoundError
from app.services.public_clusters import CacheClient, get_redis_client

router = APIRouter(prefix="/opportunities", tags=["public"])


def get_cache_client() -> CacheClient:
    """FastAPI 依赖：机会简报缓存客户端；测试可覆盖为 fake/故障 stub。"""
    return get_redis_client()


@router.get("/{cluster_id}", response_model=OpportunityBriefResponse)
async def public_opportunity_brief(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[CacheClient, Depends(get_cache_client)],
    response: Response,
) -> OpportunityBriefResponse:
    """返回已发布簇的机会简报；草稿/归档/缺快照统一 404。

    异常:
        HTTPException 404: 簇不可公开见。
        HTTPException 503: 机会简报被配置关闭。
    """
    cfg = get_opportunity_config()
    try:
        brief = await get_opportunity_brief(
            session,
            cluster_id=cluster_id,
            redis_client=cache,
            config=cfg,
        )
    except ClusterNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="需求簇不存在",
            headers={"Cache-Control": "no-store"},
        ) from exc
    except OpportunityDisabledError as exc:
        raise HTTPException(
            status_code=503,
            detail="机会简报暂未开放",
            headers={"Cache-Control": "no-store"},
        ) from exc
    response.headers["Cache-Control"] = f"public, max-age={cfg.cache_ttl_seconds}"
    return brief
