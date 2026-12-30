"""鉴权与登录路由（DR-041）：注册 / 登录 / 刷新 / 登出 / 当前用户。

令牌只通过 httpOnly Cookie 下发（不回 JSON）；所有错误统一 `{code, message, trace_id}`。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth_config import AuthConfig, get_auth_config
from app.config import Settings, get_settings
from app.db import get_session
from app.deps.auth import require_active_user
from app.errors import error_response, get_trace_id
from app.models.users import AppUser
from app.schemas.auth import AuthResponse, AuthUser, CredentialsRequest
from app.schemas.engagement import AccountDeleteRequest
from app.services import account as account_service
from app.services import auth as auth_service
from app.services.account import AdminAccountDeleteForbiddenError
from app.services.auth import (
    AuthError,
    AuthSessionResult,
    UnauthorizedError,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_auth_cookies(
    response: Response,
    *,
    result: AuthSessionResult,
    settings: Settings,
    config: AuthConfig,
) -> None:
    """在响应上写入 access/refresh 两个 httpOnly Cookie（Path/有效期/安全标记按配置）。"""
    response.set_cookie(
        key=config.access_cookie_name,
        value=result.access_token,
        max_age=settings.access_token_minutes * 60,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    response.set_cookie(
        key=config.refresh_cookie_name,
        value=result.refresh_token,
        max_age=settings.refresh_token_days * 86400,
        path=config.refresh_cookie_path,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )


def _clear_auth_cookies(response: Response, *, settings: Settings, config: AuthConfig) -> None:
    """清除两个登录 Cookie（路径必须与写入时一致才能覆盖）。"""
    response.delete_cookie(
        key=config.access_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    response.delete_cookie(
        key=config.refresh_cookie_name,
        path=config.refresh_cookie_path,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )


def _auth_error_response(request: Request, exc: AuthError) -> JSONResponse:
    """把业务异常转成统一错误响应。"""
    return error_response(
        request,
        exc.status_code,
        exc.code,
        exc.message,
        headers=exc.headers or None,
    )


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=AuthResponse)
async def register(
    payload: CredentialsRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Any:
    """注册普通用户并自动登录（设置双令牌 Cookie）。"""
    settings = get_settings()
    config = get_auth_config()
    try:
        result = await auth_service.register(
            session,
            email=payload.email,
            password=payload.password,
            settings=settings,
            config=config,
            trace_id=get_trace_id(request),
        )
    except AuthError as exc:
        return _auth_error_response(request, exc)
    _set_auth_cookies(response, result=result, settings=settings, config=config)
    return AuthResponse(user=AuthUser.model_validate(result.user))


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: CredentialsRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Any:
    """邮箱 + 密码登录；成功下发双令牌 Cookie，锁定/失败返回统一错误体。"""
    settings = get_settings()
    config = get_auth_config()
    try:
        result = await auth_service.login(
            session,
            email=payload.email,
            password=payload.password,
            settings=settings,
            config=config,
            trace_id=get_trace_id(request),
        )
    except AuthError as exc:
        return _auth_error_response(request, exc)
    _set_auth_cookies(response, result=result, settings=settings, config=config)
    return AuthResponse(user=AuthUser.model_validate(result.user))


@router.post("/refresh", response_model=AuthResponse)
async def refresh(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
) -> Any:
    """用 refresh Cookie 轮换双令牌；无效/过期返回 401 并清 Cookie。"""
    settings = get_settings()
    config = get_auth_config()
    refresh_token = request.cookies.get(config.refresh_cookie_name)
    try:
        result = await auth_service.refresh_session(
            session,
            refresh_token=refresh_token,
            settings=settings,
            config=config,
            trace_id=get_trace_id(request),
        )
    except AuthError as exc:
        error_resp = _auth_error_response(request, exc)
        _clear_auth_cookies(error_resp, settings=settings, config=config)
        return error_resp
    _set_auth_cookies(response, result=result, settings=settings, config=config)
    return AuthResponse(user=AuthUser.model_validate(result.user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> Response:
    """撤销当前刷新令牌对应的会话并清除双 Cookie（幂等 204）。"""
    settings = get_settings()
    config = get_auth_config()
    refresh_token = request.cookies.get(config.refresh_cookie_name)
    try:
        await auth_service.logout_session(
            session,
            refresh_token=refresh_token,
            config=config,
            trace_id=get_trace_id(request),
        )
    except AuthError as exc:
        return _auth_error_response(request, exc)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_auth_cookies(response, settings=settings, config=config)
    return response


@router.get("/me", response_model=AuthResponse)
async def me(request: Request, session: AsyncSession = Depends(get_session)) -> Any:
    """返回当前登录用户（读取 access Cookie 并查库校验启用状态）。"""
    settings = get_settings()
    config = get_auth_config()
    access_token = request.cookies.get(config.access_cookie_name)
    user = await auth_service.resolve_access_user(
        session,
        access_token=access_token,
        settings=settings,
    )
    if user is None:
        return _auth_error_response(request, UnauthorizedError())
    return AuthResponse(user=AuthUser.model_validate(user))


@router.delete("/account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    payload: AccountDeleteRequest,
    request: Request,
    user: AppUser = Depends(require_active_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """删除当前普通用户：校验密码、清除收藏/反馈/会话并写无个人标识删除记录。

    管理员用户禁止自助删除；当前密码不正确返回 401 且不删除任何数据；成功后清双 Cookie。
    """
    settings = get_settings()
    config = get_auth_config()
    try:
        await account_service.delete_account(
            session,
            user=user,
            password=payload.password,
            config=config,
            trace_id=get_trace_id(request),
        )
    except AdminAccountDeleteForbiddenError as exc:
        return error_response(request, exc.status_code, exc.code, exc.message)
    except AuthError as exc:
        return _auth_error_response(request, exc)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_auth_cookies(response, settings=settings, config=config)
    return response
