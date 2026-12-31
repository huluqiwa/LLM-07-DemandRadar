"""DR-045 后台更新日志路由（查看 + 立即生成，受 `/api/admin/*` 中间件保护）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.auth_config import get_auth_config
from app.db import get_session
from app.deps.auth import require_admin_actor
from app.errors import error_response, get_trace_id
from app.schemas.tasks_admin import (
    UpdateLogGenerateRequest,
    UpdateLogListResponse,
)
from app.services import update_log as update_log_service
from app.services.update_log import UpdateLogInputError
from app.tasks_config import get_tasks_config

router = APIRouter(prefix="/admin/logs", tags=["admin-logs"])


@router.get("", response_model=UpdateLogListResponse)
async def list_logs(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> Any:
    """按 log_date 倒序返回最近更新日志。"""
    cfg = get_tasks_config()
    effective = cfg.update_log_history_limit if limit is None else limit
    if effective > cfg.update_log_max_limit:
        return error_response(request, 422, "invalid_request", "每页条数超过上限")
    items, total = await update_log_service.list_update_logs(session, limit=effective)
    return UpdateLogListResponse(items=items, total=total)


@router.post("/generate")
async def generate_log(
    request: Request,
    payload: UpdateLogGenerateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """生成/覆盖指定业务日（缺省今天）的更新日志，并失效公共缓存。"""
    try:
        target_date = update_log_service.parse_log_date(payload.date)
    except UpdateLogInputError as exc:
        return error_response(request, 422, "invalid_request", str(exc))
    item = await update_log_service.write_daily_update_log(session, target_date, invalidate=True)
    write_audit_event(
        "update_log_generated",
        result="success",
        user_id=actor,
        role="admin",
        method="POST",
        path="/api/admin/logs/generate",
        reason=(
            f"log_date={item.log_date.isoformat()};new_clusters={item.new_clusters};"
            f"published_clusters={item.published_clusters}"
        ),
        trace_id=get_trace_id(request),
        config=get_auth_config(),
    )
    return {"item": item}
