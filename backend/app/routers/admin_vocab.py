"""后台词表配置路由（DR-044）：主题词表 / 意图词表的 CRUD、试跑与导出。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_admin_actor
from app.errors import error_response, get_trace_id
from app.schemas.public import BIGINT_MAX
from app.schemas.vocab_admin import (
    IntentTermCreateRequest,
    IntentTermDryrunRequest,
    IntentTermDryrunResponse,
    IntentTermExportResponse,
    IntentTermListResponse,
    IntentTermUpdateRequest,
    ThemeCreateRequest,
    ThemeDryrunRequest,
    ThemeDryrunResponse,
    ThemeExportResponse,
    ThemeListResponse,
    ThemeUpdateRequest,
)
from app.services import vocab_admin as service
from app.services.vocab_admin import VocabAdminError

themes_router = APIRouter(prefix="/admin/themes", tags=["admin-themes"])
intent_router = APIRouter(prefix="/admin/intent-terms", tags=["admin-intent-terms"])


def _error(request: Request, exc: VocabAdminError) -> Any:
    return error_response(request, exc.status_code, exc.code, exc.message)


@themes_router.get("", response_model=ThemeListResponse)
async def list_themes(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    include_inactive: Annotated[bool, Query()] = True,
) -> Any:
    """主题词表列表（含命中证据数与未命中候选池总数）。"""
    try:
        return await service.list_themes_admin(session, include_inactive=include_inactive)
    except VocabAdminError as exc:
        return _error(request, exc)


@themes_router.post("", status_code=201)
async def create_theme(
    request: Request,
    payload: ThemeCreateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """新建主题规则；保存后下次归类立即生效。"""
    try:
        item = await service.create_theme(
            session, payload, operator_id=actor, trace_id=get_trace_id(request)
        )
        return {"theme": item}
    except VocabAdminError as exc:
        return _error(request, exc)


@themes_router.post("/dryrun", response_model=ThemeDryrunResponse)
async def dryrun_themes(
    request: Request,
    payload: ThemeDryrunRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """主题草稿试跑：最近 1000 条证据对比当前/草稿规则，严格只读。"""
    try:
        return await service.dryrun_themes(
            session, payload, operator_id=actor, trace_id=get_trace_id(request)
        )
    except VocabAdminError as exc:
        return _error(request, exc)


@themes_router.get("/export", response_model=ThemeExportResponse)
async def export_themes(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """导出当前 DB 主题词表。"""
    try:
        return await service.export_themes(
            session, operator_id=actor, trace_id=get_trace_id(request)
        )
    except VocabAdminError as exc:
        return _error(request, exc)


@themes_router.patch(
    "/{theme_id}",
)
async def update_theme(
    request: Request,
    theme_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: ThemeUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """编辑主题规则（code 不可改；保存后下次归类生效）。"""
    try:
        item = await service.update_theme(
            session,
            theme_id,
            payload,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
        return {"theme": item}
    except VocabAdminError as exc:
        return _error(request, exc)


@intent_router.get("", response_model=IntentTermListResponse)
async def list_intent_terms(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    term_type: Annotated[str | None, Query()] = None,
) -> Any:
    """意图词表列表（可按 evaluative/category 过滤）。"""
    try:
        return await service.list_intent_terms_admin(session, term_type=term_type)
    except VocabAdminError as exc:
        return _error(request, exc)


@intent_router.post("", status_code=201)
async def create_intent_term(
    request: Request,
    payload: IntentTermCreateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """新建意图词；保存后清空参考缓存并广播刷新其他 API 进程。"""
    try:
        item = await service.create_intent_term(
            session, payload, operator_id=actor, trace_id=get_trace_id(request)
        )
        return {"item": item}
    except VocabAdminError as exc:
        return _error(request, exc)


@intent_router.post("/dryrun", response_model=IntentTermDryrunResponse)
async def dryrun_intent_terms(
    request: Request,
    payload: IntentTermDryrunRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """意图词草稿试跑：最近 1000 条搜索词对比意图分布，严格只读。"""
    try:
        return await service.dryrun_intent_terms(
            session, payload, operator_id=actor, trace_id=get_trace_id(request)
        )
    except VocabAdminError as exc:
        return _error(request, exc)


@intent_router.get("/export", response_model=IntentTermExportResponse)
async def export_intent_terms(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """导出当前 DB 意图词表。"""
    try:
        return await service.export_intent_terms(
            session, operator_id=actor, trace_id=get_trace_id(request)
        )
    except VocabAdminError as exc:
        return _error(request, exc)


@intent_router.patch(
    "/{term_id}",
)
async def update_intent_term(
    request: Request,
    term_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: IntentTermUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """编辑意图词（词条/品类/权重/启停）；保存后刷新参考缓存。"""
    try:
        item = await service.update_intent_term(
            session,
            term_id,
            payload,
            operator_id=actor,
            trace_id=get_trace_id(request),
        )
        return {"item": item}
    except VocabAdminError as exc:
        return _error(request, exc)
