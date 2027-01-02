"""DR-054 机会简报导出/分享用户路由：导出、创建/列表/撤销分享（需登录）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response, get_trace_id
from app.export_config import get_export_config
from app.models.users import AppUser
from app.schemas.opportunity_export import (
    OpportunityExportRequest,
    OpportunityExportResponse,
    PublicExportConfig,
    ShareCreateRequest,
    ShareCreateResponse,
    ShareListResponse,
)
from app.schemas.public import BIGINT_MAX
from app.services import opportunity_export as export_service
from app.services.opportunity_export import ExportError

router = APIRouter(prefix="/opportunities", tags=["opportunity-export"])
share_router = APIRouter(prefix="/shares", tags=["opportunity-export"])
config_router = APIRouter(prefix="/export", tags=["opportunity-export"])


def _error(request: Request, exc: ExportError) -> Any:
    """把导出/分享业务异常映射为统一错误体（不缓存）。"""
    return error_response(
        request,
        exc.status_code,
        exc.code,
        exc.message,
        headers={"Cache-Control": "no-store"},
    )


@config_router.get("/config", response_model=PublicExportConfig)
async def public_export_config(response: Response) -> PublicExportConfig:
    """公开前端所需的导出/分享配置（启用开关与有效期选项）。"""
    cfg = get_export_config()
    response.headers["Cache-Control"] = "no-store"
    return PublicExportConfig(
        enabled=cfg.enabled,
        share_ttl_days=cfg.share_ttl_days,
        share_min_ttl_days=cfg.share_min_ttl_days,
        share_max_ttl_days=cfg.share_max_ttl_days,
        share_option_days=list(cfg.share_option_days),
    )


@router.post("/{cluster_id}/exports", response_model=OpportunityExportResponse)
async def export_opportunity(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: OpportunityExportRequest,
    request: Request,
    response: Response,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """导出机会简报（Markdown/JSON/PDF 记录）；需登录并写 export_log。"""
    try:
        result = await export_service.export_brief(
            session,
            user_id=int(user.id),
            cluster_id=cluster_id,
            format=payload.format,
        )
    except ExportError as exc:
        return _error(request, exc)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/{cluster_id}/shares", response_model=ShareCreateResponse)
async def create_opportunity_share(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: ShareCreateRequest,
    request: Request,
    response: Response,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """创建只读分享链接；token 只在本次响应返回。"""
    try:
        result = await export_service.create_share(
            session,
            user_id=int(user.id),
            actor_role=user.role,
            cluster_id=cluster_id,
            expires_days=payload.expires_days,
            trace_id=get_trace_id(request),
        )
    except ExportError as exc:
        return _error(request, exc)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/{cluster_id}/shares", response_model=ShareListResponse)
async def list_opportunity_shares(
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    request: Request,
    response: Response,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    """列出当前用户对某簇的分享链接（不含 token）。"""
    try:
        result = await export_service.list_shares(
            session,
            user_id=int(user.id),
            cluster_id=cluster_id,
            limit=limit,
        )
    except ExportError as exc:
        return _error(request, exc)
    response.headers["Cache-Control"] = "no-store"
    return result


@share_router.delete("/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_opportunity_share(
    share_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    request: Request,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Response:
    """撤销分享链接（owner 或管理员）；重复撤销幂等返回 204。"""
    try:
        await export_service.revoke_share(
            session,
            actor_id=int(user.id),
            actor_role=user.role,
            share_id=share_id,
            trace_id=get_trace_id(request),
        )
    except ExportError as exc:
        return _error(request, exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
