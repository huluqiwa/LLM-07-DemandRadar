"""DR-054 只读分享公开路由：按 token 读取已发布机会简报（无需登录）。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import error_response
from app.schemas.opportunity_export import SharedOpportunityResponse
from app.services import opportunity_export as export_service
from app.services.opportunity_export import ExportError

router = APIRouter(prefix="/shared/opportunities", tags=["shared"])


@router.get("/{token}", response_model=SharedOpportunityResponse)
async def read_shared_opportunity(
    token: Annotated[str, Path(min_length=1)],
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """返回只读分享的机会简报；无效/过期/撤销/簇不可见统一 404，不缓存。"""
    try:
        result = await export_service.get_shared_brief(session, token=token)
    except ExportError as exc:
        return error_response(
            request,
            exc.status_code,
            exc.code,
            exc.message,
            headers={"Cache-Control": "no-store"},
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return result
