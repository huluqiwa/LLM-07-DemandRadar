"""DR-047 采集目录后台路由（受 `/api/admin/*` 中间件保护）。"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog_config import get_catalog_config
from app.db import get_session
from app.deps.auth import require_admin_actor
from app.errors import error_response, get_trace_id
from app.schemas.catalog_admin import (
    CatalogAddRequest,
    CatalogAddResponse,
    CatalogBackfillResponse,
    CatalogCategoryItem,
    CatalogListResponse,
    CatalogSearchResponse,
    CatalogUpdateRequest,
)
from app.services import catalog as service
from app.services.catalog import CatalogError

router = APIRouter(prefix="/admin/catalog", tags=["admin-catalog"])

_background_tasks: set[asyncio.Task[None]] = set()


def _error(request: Request, exc: CatalogError) -> Any:
    return error_response(request, exc.status_code, exc.code, exc.message)


def _schedule_backfill(product_id: int, task_run_id: int) -> None:
    async def _runner() -> None:
        await service.run_catalog_backfill(product_id, task_run_id)

    task = asyncio.create_task(_runner())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


@router.get("/search", response_model=CatalogSearchResponse)
async def search_apps(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    q: Annotated[str, Query(min_length=1, max_length=50)],
) -> Any:
    """搜索 App Store 候选（只读，不写库）。"""
    try:
        return await service.search_catalog(session, q)
    except CatalogError as exc:
        return _error(request, exc)


@router.get("/categories", response_model=list[CatalogCategoryItem])
async def list_categories(
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """品类下拉项。"""
    return await service.list_categories(session)


@router.get("", response_model=CatalogListResponse)
async def list_catalog(
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    q: Annotated[str | None, Query(max_length=50)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    category: Annotated[str | None, Query(max_length=50)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int | None, Query(ge=1)] = None,
) -> Any:
    """分页查询目录产品（含采集状态/最近成功/覆盖）。"""
    cfg = get_catalog_config()
    return await service.list_catalog(
        session,
        query=q,
        status=status,
        category_code=category,
        page=page,
        size=size,
        config=cfg,
    )


@router.post("", status_code=201, response_model=CatalogAddResponse)
async def add_product(
    request: Request,
    payload: CatalogAddRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """收录目录；已存在返回 200，稀疏/样本未知返回 409 需确认。"""
    try:
        result = await service.add_catalog_product(
            session,
            track_id=payload.track_id,
            category_code=payload.category_code,
            aliases=payload.aliases,
            note=payload.note,
            confirm_sparse=payload.confirm_sparse,
            actor_id=actor,
            actor_role="admin",
            trace_id=get_trace_id(request),
            path="/api/admin/catalog",
        )
    except CatalogError as exc:
        return _error(request, exc)
    if not result.created:
        response.status_code = 200
    elif result.backfill_task_id is not None:
        _schedule_backfill(result.product.id, result.backfill_task_id)
    return result


@router.patch("/{product_id}")
async def update_product(
    request: Request,
    product_id: int,
    payload: CatalogUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """改品类/启停/备注；只写审计，不改历史证据。"""
    fields = payload.model_fields_set
    try:
        item = await service.update_catalog_product(
            session,
            product_id=product_id,
            category_code=payload.category_code if "category_code" in fields else None,
            collect_enabled=payload.collect_enabled if "collect_enabled" in fields else None,
            note=payload.note,
            note_provided="note" in fields,
            actor_id=actor,
            actor_role="admin",
            trace_id=get_trace_id(request),
            path=f"/api/admin/catalog/{product_id}",
        )
    except CatalogError as exc:
        return _error(request, exc)
    return {"product": item}


@router.post("/{product_id}/backfill", status_code=202, response_model=CatalogBackfillResponse)
async def retry_backfill(
    request: Request,
    product_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """手动重试单产品补采。"""
    try:
        task_id = await service.start_catalog_backfill(
            session, product_id=product_id, actor_id=actor, actor_role="admin"
        )
    except CatalogError as exc:
        return _error(request, exc)
    _schedule_backfill(product_id, task_id)
    return CatalogBackfillResponse(task_run_id=task_id, product_id=product_id, status="running")
