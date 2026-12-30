"""登录用户反馈路由（DR-042）：写候选池，重复提交按用户命名空间幂等。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response
from app.models.users import AppUser
from app.schemas.engagement import FeedbackCreateRequest, FeedbackResponse
from app.services import feedback as feedback_service
from app.services.feedback import FeedbackError

router = APIRouter(prefix="/feedback", tags=["feedback"])


@router.post("", response_model=FeedbackResponse)
async def create_feedback(
    payload: FeedbackCreateRequest,
    request: Request,
    response: Response,
    user: Annotated[AppUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Any:
    """提交反馈到候选池（pending）；新建返回 201，同键重放返回 200 + 原记录。"""
    try:
        outcome = await feedback_service.create_feedback(
            session,
            user_id=user.id,
            target_type=payload.target_type,
            target_id=payload.target_id,
            content=payload.content,
            idempotency_key=idempotency_key,
        )
    except FeedbackError as exc:
        return error_response(request, exc.status_code, exc.code, exc.message)
    response.status_code = 201 if outcome.created else 200
    return FeedbackResponse(feedback_id=outcome.feedback_id, status=outcome.status)
