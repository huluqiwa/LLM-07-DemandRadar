"""后台簇审核发布路由（DR-043）：受 `/api/admin/*` 中间件保护，管理员身份取中间件查库结果。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_admin_actor
from app.errors import error_response, get_trace_id
from app.schemas.admin_clusters import (
    AdminClusterDetailResponse,
    AdminClusterListResponse,
    AdminClusterMergeRequest,
    AdminClusterMergeResponse,
    AdminClusterPublishResponse,
    AdminClusterSplitRequest,
    AdminClusterSplitResponse,
    AdminClusterStateResponse,
    AdminClusterUpdateRequest,
)
from app.schemas.public import BIGINT_MAX
from app.services import cluster_admin as service
from app.services.cluster_admin import ClusterAdminError, PublishBlockedError

router = APIRouter(prefix="/admin/clusters", tags=["admin-clusters"])


def _error_response(request: Request, exc: ClusterAdminError) -> Any:
    extra = {"reasons": exc.reasons} if isinstance(exc, PublishBlockedError) else None
    return error_response(
        request,
        exc.status_code,
        exc.code,
        exc.message,
        extra=extra,
    )


@router.get("", response_model=AdminClusterListResponse)
async def list_admin_clusters(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    status: Annotated[str, Query()] = "draft",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int | None, Query(ge=1)] = None,
    q: Annotated[str | None, Query()] = None,
) -> Any:
    """按状态/关键词分页列出簇，带真实计数与门禁缺口。"""
    try:
        return await service.list_admin_clusters(session, status=status, page=page, size=size, q=q)
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.get("/{cluster_id}", response_model=AdminClusterDetailResponse)
async def get_admin_cluster(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """簇审核详情：工作字段、成员摘要（无 body）、版本历史。"""
    try:
        return await service.get_admin_cluster_detail(session, cluster_id)
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.patch("/{cluster_id}", response_model=AdminClusterDetailResponse)
async def update_admin_cluster(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: AdminClusterUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """编辑簇工作字段（标题/一句话/场景标签/人群标签/反证）；不写快照不改前台。"""
    try:
        return await service.update_admin_cluster(
            session,
            cluster_id,
            payload,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.post("/{cluster_id}/publish", response_model=AdminClusterPublishResponse)
async def publish_cluster(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """发布草稿簇或重新发布已发布簇：过门禁、version+1、写新快照并失效缓存。"""
    try:
        return await service.publish_cluster(
            session,
            cluster_id,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.post("/{cluster_id}/unpublish", response_model=AdminClusterStateResponse)
async def unpublish_cluster(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """下架已发布簇回草稿（前台隐藏，快照保留）。"""
    try:
        return await service.unpublish_cluster(
            session,
            cluster_id,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.post("/{cluster_id}/archive", response_model=AdminClusterStateResponse)
async def archive_cluster(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """归档已发布簇（终态，前台 404，快照/证据保留）。"""
    try:
        return await service.archive_cluster(
            session,
            cluster_id,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.post("/{cluster_id}/merge", response_model=AdminClusterMergeResponse)
async def merge_admin_clusters(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: AdminClusterMergeRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """把路径 source 簇合并进 body.target_id（仅同品类同主题草稿簇）。"""
    try:
        return await service.merge_admin_clusters(
            session,
            cluster_id,
            payload.target_id,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
    except ClusterAdminError as exc:
        return _error_response(request, exc)


@router.post("/{cluster_id}/split", response_model=AdminClusterSplitResponse)
async def split_admin_cluster(
    request: Request,
    cluster_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: AdminClusterSplitRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """从草稿簇拆出非空真子集为新草稿簇。"""
    try:
        return await service.split_admin_cluster(
            session,
            cluster_id,
            payload.evidence_ids,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
    except ClusterAdminError as exc:
        return _error_response(request, exc)
