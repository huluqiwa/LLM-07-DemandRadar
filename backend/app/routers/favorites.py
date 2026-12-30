"""收藏路由（DR-042）：登录用户收藏/取消收藏/收藏 ID 列表。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response
from app.models.users import AppUser
from app.schemas.engagement import (
    FavoriteCreateRequest,
    FavoriteListResponse,
    FavoriteResponse,
)
from app.schemas.public import BIGINT_MAX
from app.services import favorites as favorites_service
from app.services.favorites import FavoriteError

router = APIRouter(prefix="/favorites", tags=["favorites"])


def _favorite_error(request: Request, exc: FavoriteError) -> Any:
    """把收藏业务异常转成统一错误体。"""
    return error_response(request, exc.status_code, exc.code, exc.message)


@router.post("", response_model=FavoriteResponse)
async def create_favorite(
    payload: FavoriteCreateRequest,
    request: Request,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Any:
    """收藏已发布需求簇；同一用户同一簇始终只保留一行，重复提交返回同一结果。"""
    try:
        outcome = await favorites_service.create_favorite(
            session,
            user_id=user.id,
            cluster_id=payload.cluster_id,
            idempotency_key=idempotency_key,
        )
    except FavoriteError as exc:
        return _favorite_error(request, exc)
    return FavoriteResponse(
        cluster_id=outcome.cluster_id,
        favorited=True,
        created_at=outcome.created_at,
    )


@router.delete("/{cluster_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_favorite(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Response:
    """取消收藏（自然幂等：未收藏或簇不存在也返回 204，不暴露簇状态）。"""
    await favorites_service.delete_favorite(session, user_id=user.id, cluster_id=cluster_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("", response_model=FavoriteListResponse)
async def list_favorites(
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> FavoriteListResponse:
    """返回当前用户收藏的已发布簇 ID 列表（按收藏时间倒序）。"""
    ids = await favorites_service.list_favorite_cluster_ids(session, user_id=user.id)
    return FavoriteListResponse(cluster_ids=ids)
