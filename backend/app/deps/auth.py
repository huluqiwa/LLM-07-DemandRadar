"""登录态依赖：从 `dr_access` Cookie 解析当前启用用户（DR-042 起收藏/反馈/用户删除复用）。"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth_config import get_auth_config
from app.db import get_session
from app.models.users import AppUser
from app.services.auth import UnauthorizedError, resolve_access_user


async def require_active_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> AppUser:
    """校验 access Cookie 并按库返回启用用户；缺失/无效/过期/已删/停用统一 401。

    参数:
        request: 当前请求（读取 access Cookie）。
        session: 数据库会话。
    异常:
        UnauthorizedError: 未登录或登录态无效。
    """
    cfg = get_auth_config()
    access_token = request.cookies.get(cfg.access_cookie_name)
    user = await resolve_access_user(session, access_token=access_token)
    if user is None:
        raise UnauthorizedError()
    return user


def require_admin_actor(request: Request) -> int:
    """取 `/api/admin/*` 中间件查库校验后写入的管理员主键；缺失视为未登录（401 兜底）。"""
    actor = getattr(request.state, "admin_user_id", None)
    if not isinstance(actor, int):
        raise UnauthorizedError()
    return actor
