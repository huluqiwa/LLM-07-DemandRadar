"""DR-051 按词异步补采路由：创建任务、轮询本人临时结果。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response
from app.models.users import AppUser
from app.on_demand_config import get_on_demand_config
from app.schemas.on_demand import (
    OnDemandCreateRequest,
    OnDemandItem,
    OnDemandJob,
    OnDemandJobListResponse,
)
from app.schemas.public import BIGINT_MAX
from app.services import on_demand as service
from app.services.on_demand import OnDemandError

router = APIRouter(prefix="/on-demand-jobs", tags=["search"])


def _to_api(row: service.OnDemandJobRow) -> OnDemandJob:
    return OnDemandJob(
        id=row.id,
        keyword=row.keyword,
        status=row.status,  # type: ignore[arg-type]
        item_count=row.item_count,
        error_message=row.error_message,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        expires_at=row.expires_at,
        poll_seconds=get_on_demand_config().poll_seconds,
        items=[
            OnDemandItem(
                id=item.id,
                track_id=item.track_id,
                product_name=item.product_name,
                source_url=item.source_url,
                rating=item.rating,
                review_date=item.review_date,
                summary_60=item.summary_60,
            )
            for item in row.items
        ],
    )


def _error(request: Request, exc: OnDemandError) -> Any:
    return error_response(request, exc.status_code, exc.code, exc.message)


@router.post("", response_model=OnDemandJob, status_code=status.HTTP_202_ACCEPTED)
async def create_on_demand_job(
    payload: OnDemandCreateRequest,
    request: Request,
    response: Response,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """创建按词补采任务；后台执行，立即返回 202。"""
    try:
        row = await service.create_on_demand_job(
            session, user_id=int(user.id), raw_keyword=payload.keyword
        )
    except OnDemandError as exc:
        return _error(request, exc)
    service.schedule_on_demand_job(row.id)
    response.status_code = status.HTTP_202_ACCEPTED
    return _to_api(row)


@router.get("", response_model=OnDemandJobListResponse)
async def list_on_demand_jobs(
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OnDemandJobListResponse:
    """本人最近 10 个未过期补采任务。"""
    rows = await service.list_on_demand_jobs(session, user_id=int(user.id))
    return OnDemandJobListResponse(items=[_to_api(row) for row in rows], total=len(rows))


@router.get("/{job_id}", response_model=OnDemandJob)
async def get_on_demand_job(
    job_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    request: Request,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """轮询本人任务；过期/非本人 404。"""
    try:
        row = await service.get_on_demand_job(session, user_id=int(user.id), job_id=job_id)
    except OnDemandError as exc:
        return _error(request, exc)
    return _to_api(row)
