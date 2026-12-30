"""后台待处理反馈列表路由（DR-042）：受 `/api/admin/*` 中间件保护，只读。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import error_response
from app.feedback_config import get_feedback_config
from app.schemas.engagement import AdminFeedbackItem, AdminFeedbackListResponse
from app.services import feedback as feedback_service

router = APIRouter(prefix="/admin/feedback", tags=["admin"])


@router.get("", response_model=AdminFeedbackListResponse)
async def list_admin_feedback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int | None, Query(ge=1)] = None,
) -> Any:
    """返回待处理反馈列表（默认取配置值，不得超过配置上限；不含用户标识/邮箱）。"""
    cfg = get_feedback_config()
    effective_limit = cfg.admin_list_default_limit if limit is None else limit
    if effective_limit > cfg.admin_list_max_limit:
        return error_response(request, 422, "invalid_request", "每页条数超过上限")
    rows, total = await feedback_service.list_pending_feedback(session, limit=effective_limit)
    return AdminFeedbackListResponse(
        items=[
            AdminFeedbackItem(
                id=row.id,
                target_type=row.target_type,
                target_id=row.target_id,
                content=row.content,
                status=row.status,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
    )
