"""DR-049 监控词路由：登录用户增删查 + 后台禁用。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response, get_trace_id
from app.models.users import AppUser
from app.rate_limit import window_allows
from app.schemas.public import BIGINT_MAX
from app.schemas.watch import (
    AdminWatchKeywordListResponse,
    AdminWatchStatusRequest,
    WatchHitItem,
    WatchKeywordCreateRequest,
    WatchKeywordItem,
    WatchKeywordListResponse,
)
from app.services import watch_keywords as watch_service
from app.services.public_clusters import get_redis_client
from app.services.watch_keywords import WatchError, keyword_key
from app.text_validation import has_unsafe_chars
from app.watch_config import get_watch_config

router = APIRouter(prefix="/watch-keywords", tags=["watch"])
admin_router = APIRouter(prefix="/admin/watch-keywords", tags=["admin"])

_IDEMPOTENCY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{8,64}")


def get_cache_client() -> Any:
    """Redis 依赖：测试可覆盖；故障时 window_allows 放行。"""
    return get_redis_client()


async def _enforce_daily_quota(cache: Any, user_id: int, request: Request) -> Any:
    """按用户+业务日限制监控词写操作（新增/删除都计数）。"""
    cfg = get_watch_config()
    tz = ZoneInfo(get_settings().tz)
    day = datetime.now(tz).date().isoformat()
    allowed = await window_allows(
        cache,
        key=f"watch:write:{user_id}:{day}",
        limit=cfg.daily_max_per_user,
        window_seconds=86_400,
        gate="watch_write",
    )
    if not allowed:
        return error_response(
            request,
            429,
            "watch_rate_limited",
            "监控词操作次数已达上限，请明天再试",
        )
    return None


def _error(request: Request, exc: WatchError) -> Any:
    return error_response(request, exc.status_code, exc.code, exc.message)


def _idem_cache_key(user_id: int, idempotency_key: str) -> str:
    return f"watch:idem:{user_id}:{idempotency_key}"


async def _check_idempotency_conflict(
    cache: Any, *, user_id: int, idempotency_key: str | None, raw_keyword: str, request: Request
) -> Any:
    """同一 Idempotency-Key 用于不同监控词时返回 409；缓存故障放行。"""
    if not idempotency_key:
        return None
    try:
        stored = await cache.get(_idem_cache_key(user_id, idempotency_key))
    except Exception:  # noqa: BLE001 - 缓存故障不阻断主流程
        return None
    if isinstance(stored, bytes):
        stored = stored.decode("utf-8", errors="replace")
    if stored is None or stored == keyword_key(raw_keyword):
        return None
    return error_response(request, 409, "idempotency_conflict", "同一请求标识已用于不同监控词")


async def _remember_idempotency(
    cache: Any, *, user_id: int, idempotency_key: str | None, raw_keyword: str
) -> None:
    if not idempotency_key:
        return
    try:
        await cache.set(
            _idem_cache_key(user_id, idempotency_key),
            keyword_key(raw_keyword),
            ex=86_400,
        )
    except Exception:  # noqa: BLE001 - 缓存故障不阻断主流程
        return


def _row_to_item(row: watch_service.WatchKeywordRow) -> WatchKeywordItem:
    return WatchKeywordItem(
        id=row.id,
        keyword=row.keyword,
        status=row.status,  # type: ignore[arg-type]
        last_checked_at=row.last_checked_at,
        last_hit_at=row.last_hit_at,
        hit_count=row.hit_count,
        last_error=row.last_error,
        created_at=row.created_at,
        hits=[
            WatchHitItem(
                id=hit.id,
                source=hit.source,
                term=hit.term,
                last_seen=hit.last_seen,
                seen_count=hit.seen_count,
                position=hit.position,
            )
            for hit in row.hits
        ],
    )


def _validate_idempotency(raw: str | None, request: Request) -> Any:
    """可选 Idempotency-Key：存在时只允许安全字符与 8–64 长度。"""
    if raw is None:
        return None
    key = raw.strip()
    if not _IDEMPOTENCY_PATTERN.fullmatch(key) or has_unsafe_chars(key):
        return error_response(request, 422, "invalid_request", "幂等键不合法")
    return None


@router.get("", response_model=WatchKeywordListResponse)
async def list_watch_keywords(
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> WatchKeywordListResponse:
    """返回当前用户监控词与最近命中。"""
    rows, _has_more = await watch_service.list_watch_keywords(session, user_id=int(user.id))
    return WatchKeywordListResponse(
        items=[_row_to_item(row) for row in rows],
        total=len(rows),
        max_keywords=get_watch_config().max_keywords_per_user,
        keyword_max_chars=get_watch_config().keyword_max_chars,
    )


@router.post("", response_model=WatchKeywordItem)
async def create_watch_keyword(
    payload: WatchKeywordCreateRequest,
    request: Request,
    response: Response,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[Any, Depends(get_cache_client)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Any:
    """添加监控词；重复词返回已有记录。"""
    invalid = _validate_idempotency(idempotency_key, request)
    if invalid is not None:
        return invalid
    if idempotency_key:
        conflict = await _check_idempotency_conflict(
            cache,
            user_id=int(user.id),
            idempotency_key=idempotency_key,
            raw_keyword=payload.keyword,
            request=request,
        )
        if conflict is not None:
            return conflict
    limited = await _enforce_daily_quota(cache, int(user.id), request)
    if limited is not None:
        return limited
    try:
        row, created = await watch_service.create_watch_keyword(
            session,
            user_id=int(user.id),
            raw_keyword=payload.keyword,
            trace_id=get_trace_id(request),
        )
    except WatchError as exc:
        return _error(request, exc)
    await _remember_idempotency(
        cache,
        user_id=int(user.id),
        idempotency_key=idempotency_key,
        raw_keyword=payload.keyword,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return _row_to_item(row)


@router.delete("/{watch_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_watch_keyword(
    watch_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    request: Request,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    cache: Annotated[Any, Depends(get_cache_client)],
) -> Response:
    """删除本人监控词；不存在/非本人返回 204。"""
    limited = await _enforce_daily_quota(cache, int(user.id), request)
    if limited is not None:
        return limited
    await watch_service.delete_watch_keyword(
        session,
        user_id=int(user.id),
        watch_id=watch_id,
        trace_id=get_trace_id(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.get("", response_model=AdminWatchKeywordListResponse)
async def admin_list_watch_keywords(
    session: Annotated[AsyncSession, Depends(get_session)],
    status_filter: Annotated[Literal["active", "disabled"] | None, Query(alias="status")] = None,
) -> AdminWatchKeywordListResponse:
    """后台监控词列表；不含用户邮箱。"""
    rows = await watch_service.admin_list_watch_keywords(session, status=status_filter)
    return AdminWatchKeywordListResponse(items=[_row_to_item(row) for row in rows], total=len(rows))


@admin_router.patch("/{watch_id}", response_model=WatchKeywordItem)
async def admin_set_watch_status(
    watch_id: Annotated[int, Path(ge=1, le=BIGINT_MAX)],
    payload: AdminWatchStatusRequest,
    request: Request,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """启用/禁用监控词；管理员中间件已校验角色。"""
    try:
        row = await watch_service.admin_set_watch_status(
            session,
            watch_id=watch_id,
            status=payload.status,
            admin_id=int(user.id),
            trace_id=get_trace_id(request),
        )
    except WatchError as exc:
        return _error(request, exc)
    return _row_to_item(row)
