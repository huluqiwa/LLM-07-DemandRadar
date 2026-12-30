"""鉴权与登录服务（DR-041）：登录锁定状态机、注册、刷新令牌轮换、登出、访问令牌解析。

约定：
- 密码只存 bcrypt cost 12；刷新令牌只存 SHA-256；不记录明文密码/令牌/邮箱到日志与审计；
- 访问令牌为 HS256 JWT（claims sub/role/typ/iat/exp）；角色以数据库为准（后台中间件每请求查库）；
- 所有失败都用统一错误体 `{code, message, trace_id}`，不暴露内部细节。
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.auth_config import AuthConfig, get_auth_config
from app.auth_tokens import (
    TokenInvalidError,
    create_access_token,
    decode_access_token,
    dummy_password_hash,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    normalize_email,
    password_shape_error,
    verify_password,
)
from app.config import Settings, get_settings
from app.models.users import AppUser, UserSession


class AuthError(Exception):
    """鉴权相关业务错误的基类：携带 HTTP 状态码、错误码、用户提示与可选响应头。"""

    status_code: int = 400
    code: str = "auth_error"
    default_message: str = "请求无法完成"

    def __init__(
        self, message: str | None = None, *, headers: dict[str, str] | None = None
    ) -> None:
        self.message = message or self.default_message
        self.headers = dict(headers or {})
        super().__init__(self.message)


class InvalidCredentialsError(AuthError):
    """邮箱不存在或密码不正确（统一文案，不区分两者）。"""

    status_code = 401
    code = "invalid_credentials"
    default_message = "邮箱或密码不正确"


class AccountLockedError(AuthError):
    """连续失败达到上限后的短时锁定（带 Retry-After 秒数）。"""

    status_code = 429
    code = "account_locked"
    default_message = "尝试次数过多，请稍后再试"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(headers={"Retry-After": str(max(1, int(retry_after_seconds)))})


class AccountDisabledError(AuthError):
    """用户存在且凭据正确，但用户已被停用。"""

    status_code = 403
    code = "account_disabled"
    default_message = "用户已停用"


class InvalidRefreshError(AuthError):
    """刷新令牌缺失、过期、已撤销或不合法。"""

    status_code = 401
    code = "invalid_refresh"
    default_message = "登录已失效，请重新登录"


class UnauthorizedError(AuthError):
    """未携带访问令牌或令牌无效/过期。"""

    status_code = 401
    code = "unauthorized"
    default_message = "请先登录"


class EmailExistsError(AuthError):
    """注册时邮箱已被占用。"""

    status_code = 409
    code = "email_exists"
    default_message = "该邮箱已注册"


class AuthInputError(AuthError):
    """输入形态不合法（邮箱格式、密码规则等）。"""

    status_code = 422
    code = "invalid_request"
    default_message = "输入不符合要求"


@dataclass(slots=True)
class AuthSessionResult:
    """一次成功登录/注册/刷新后的结果：用户 + 双令牌明文（只在响应 Cookie 中下发）。"""

    user: AppUser
    access_token: str
    refresh_token: str


def _utc(value: datetime) -> datetime:
    """把数据库返回的时间统一成 UTC 时区（防御无时区值）。"""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _add_session(
    session: AsyncSession,
    user_id: int,
    *,
    settings: Settings,
    now: datetime,
) -> str:
    """新建一条刷新令牌会话行（DB 只存哈希），返回明文刷新令牌。"""
    refresh_token = generate_refresh_token()
    session.add(
        UserSession(
            user_id=user_id,
            token_hash=hash_refresh_token(refresh_token),
            expires_at=now + timedelta(days=settings.refresh_token_days),
        )
    )
    return refresh_token


def _issue_access_token(
    user: AppUser,
    *,
    settings: Settings,
    now: datetime,
) -> str:
    """为用户签发访问令牌（HS256 JWT）。"""
    return create_access_token(
        user.id,
        user.role,
        secret=settings.jwt_secret,
        expires_minutes=settings.access_token_minutes,
        now=now,
    )


async def login(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    settings: Settings | None = None,
    config: AuthConfig | None = None,
    now: datetime | None = None,
    trace_id: str | None = None,
    method: str | None = "POST",
    path: str | None = "/api/auth/login",
) -> AuthSessionResult:
    """邮箱 + 密码登录：锁定检查 → bcrypt 校验 → 失败计数/锁定 → 成功建刷新令牌会话。

    异常:
        AuthInputError: 邮箱格式不合法（422）。
        AccountLockedError: 用户处于锁定窗口内，即使密码正确也返回 429 + Retry-After。
        InvalidCredentialsError: 邮箱不存在或密码不正确（401，统一文案）。
        AccountDisabledError: 凭据正确但用户已停用（403）。
    """
    cfg = config or get_auth_config()
    cfg_settings = settings or get_settings()
    current = now or datetime.now(UTC)
    try:
        normalized_email = normalize_email(email)
    except ValueError:
        raise AuthInputError("邮箱格式不正确") from None
    if not password:
        raise AuthInputError("密码不能为空")

    user = await session.scalar(
        select(AppUser)
        .where(func.lower(AppUser.email) == normalized_email)
        .order_by(AppUser.id.asc())
        .limit(1)
        .with_for_update()
    )
    if user is None:
        # 邮箱不存在也执行一次 bcrypt 对比，避免通过响应时间判断邮箱是否存在
        await asyncio.to_thread(verify_password, password, dummy_password_hash(cfg.bcrypt_cost))
        write_audit_event(
            "login_failure",
            result="denied",
            reason="invalid_credentials",
            trace_id=trace_id,
            method=method,
            path=path,
            config=cfg,
        )
        raise InvalidCredentialsError()

    locked_until = _utc(user.locked_until) if user.locked_until is not None else None
    if locked_until is not None and locked_until > current:
        retry_after = max(1, math.ceil((locked_until - current).total_seconds()))
        write_audit_event(
            "login_locked",
            result="locked",
            user_id=user.id,
            role=user.role,
            reason="locked",
            trace_id=trace_id,
            method=method,
            path=path,
            config=cfg,
        )
        # 本次只读了锁定状态、未做写操作；主动回滚以释放 with_for_update 的行锁
        await session.rollback()
        raise AccountLockedError(retry_after)
    if locked_until is not None and locked_until <= current:
        user.failed_login_count = 0
        user.locked_until = None

    password_ok = await asyncio.to_thread(verify_password, password, user.password_hash)
    if not password_ok:
        user.failed_login_count = (user.failed_login_count or 0) + 1
        locked_now = user.failed_login_count >= cfg.max_failed_logins
        if locked_now:
            user.locked_until = current + timedelta(minutes=cfg.lock_minutes)
        user.updated_at = current
        await session.commit()
        write_audit_event(
            "login_failure",
            result="denied",
            user_id=user.id,
            role=user.role,
            reason="invalid_credentials",
            trace_id=trace_id,
            method=method,
            path=path,
            config=cfg,
        )
        if locked_now:
            write_audit_event(
                "login_locked",
                result="locked",
                user_id=user.id,
                role=user.role,
                reason="too_many_failures",
                trace_id=trace_id,
                method=method,
                path=path,
                config=cfg,
            )
        raise InvalidCredentialsError()

    if not user.is_active:
        user.failed_login_count = 0
        user.locked_until = None
        user.updated_at = current
        await session.commit()
        write_audit_event(
            "login_failure",
            result="denied",
            user_id=user.id,
            role=user.role,
            reason="account_disabled",
            trace_id=trace_id,
            method=method,
            path=path,
            config=cfg,
        )
        raise AccountDisabledError()

    user.failed_login_count = 0
    user.locked_until = None
    user.updated_at = current
    refresh_token = _add_session(session, user.id, settings=cfg_settings, now=current)
    access_token = _issue_access_token(user, settings=cfg_settings, now=current)
    await session.commit()
    write_audit_event(
        "login_success",
        result="success",
        user_id=user.id,
        role=user.role,
        trace_id=trace_id,
        method=method,
        path=path,
        config=cfg,
    )
    return AuthSessionResult(user=user, access_token=access_token, refresh_token=refresh_token)


async def register(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    settings: Settings | None = None,
    config: AuthConfig | None = None,
    now: datetime | None = None,
    trace_id: str | None = None,
) -> AuthSessionResult:
    """自助注册普通用户（role 固定 user）并自动登录（创建会话、返回双令牌）。

    异常:
        AuthInputError: 邮箱或密码形态不合法（422）。
        EmailExistsError: 邮箱已注册（409）。
    """
    cfg = config or get_auth_config()
    cfg_settings = settings or get_settings()
    current = now or datetime.now(UTC)
    try:
        normalized_email = normalize_email(email)
    except ValueError:
        raise AuthInputError("邮箱格式不正确") from None
    shape_error = password_shape_error(
        password,
        min_length=cfg.password_min_length,
        max_bytes=cfg.password_max_bytes,
    )
    if shape_error is not None:
        raise AuthInputError(shape_error)

    existing_id = await session.scalar(
        select(AppUser.id).where(func.lower(AppUser.email) == normalized_email).limit(1)
    )
    if existing_id is not None:
        raise EmailExistsError()
    password_hash = await asyncio.to_thread(hash_password, password, cost=cfg.bcrypt_cost)
    user = AppUser(
        email=normalized_email,
        password_hash=password_hash,
        role="user",
        is_active=True,
        failed_login_count=0,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise EmailExistsError() from None
    refresh_token = _add_session(session, user.id, settings=cfg_settings, now=current)
    access_token = _issue_access_token(user, settings=cfg_settings, now=current)
    await session.commit()
    write_audit_event(
        "register_success",
        result="success",
        user_id=user.id,
        role=user.role,
        trace_id=trace_id,
        method="POST",
        path="/api/auth/register",
        config=cfg,
    )
    return AuthSessionResult(user=user, access_token=access_token, refresh_token=refresh_token)


async def refresh_session(
    session: AsyncSession,
    *,
    refresh_token: str | None,
    settings: Settings | None = None,
    config: AuthConfig | None = None,
    now: datetime | None = None,
    trace_id: str | None = None,
) -> AuthSessionResult:
    """用刷新令牌换新双令牌：原子撤销旧会话行并新建 7 天会话行（轮换）。

    异常:
        InvalidRefreshError: 令牌缺失/过期/已撤销（401）。
        AccountDisabledError: 令牌对应的用户已停用（403）。
    """
    cfg = config or get_auth_config()
    cfg_settings = settings or get_settings()
    current = now or datetime.now(UTC)
    if not refresh_token:
        write_audit_event(
            "refresh_rejected",
            result="denied",
            reason="missing",
            trace_id=trace_id,
            method="POST",
            path="/api/auth/refresh",
            config=cfg,
        )
        raise InvalidRefreshError()
    token_hash = hash_refresh_token(refresh_token)
    result = await session.execute(
        update(UserSession)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > current,
        )
        .values(revoked_at=current)
        .returning(UserSession.user_id)
    )
    row = result.first()
    if row is None:
        await session.rollback()
        write_audit_event(
            "refresh_rejected",
            result="denied",
            reason="invalid_refresh",
            trace_id=trace_id,
            method="POST",
            path="/api/auth/refresh",
            config=cfg,
        )
        raise InvalidRefreshError()
    user_id = int(row[0])
    user = await session.get(AppUser, user_id)
    if user is None:
        await session.commit()
        write_audit_event(
            "refresh_rejected",
            result="denied",
            user_id=user_id,
            reason="user_missing",
            trace_id=trace_id,
            method="POST",
            path="/api/auth/refresh",
            config=cfg,
        )
        raise InvalidRefreshError()
    if not user.is_active:
        await session.commit()
        write_audit_event(
            "refresh_rejected",
            result="denied",
            user_id=user.id,
            role=user.role,
            reason="account_disabled",
            trace_id=trace_id,
            method="POST",
            path="/api/auth/refresh",
            config=cfg,
        )
        raise AccountDisabledError()
    new_refresh_token = _add_session(session, user.id, settings=cfg_settings, now=current)
    access_token = _issue_access_token(user, settings=cfg_settings, now=current)
    await session.commit()
    write_audit_event(
        "refresh_success",
        result="success",
        user_id=user.id,
        role=user.role,
        trace_id=trace_id,
        method="POST",
        path="/api/auth/refresh",
        config=cfg,
    )
    return AuthSessionResult(user=user, access_token=access_token, refresh_token=new_refresh_token)


async def logout_session(
    session: AsyncSession,
    *,
    refresh_token: str | None,
    config: AuthConfig | None = None,
    now: datetime | None = None,
    trace_id: str | None = None,
) -> None:
    """撤销当前刷新令牌对应的会话行（未匹配到也视为成功，保持幂等）。"""
    cfg = config or get_auth_config()
    current = now or datetime.now(UTC)
    if refresh_token:
        token_hash = hash_refresh_token(refresh_token)
        result = await session.execute(
            update(UserSession)
            .where(UserSession.token_hash == token_hash, UserSession.revoked_at.is_(None))
            .values(revoked_at=current)
            .returning(UserSession.user_id)
        )
        row = result.first()
        await session.commit()
        if row is not None:
            write_audit_event(
                "logout",
                result="success",
                user_id=int(row[0]),
                trace_id=trace_id,
                method="POST",
                path="/api/auth/logout",
                config=cfg,
            )


async def revoke_user_sessions(
    session: AsyncSession,
    *,
    user_id: int,
    now: datetime | None = None,
) -> int:
    """撤销某用户的全部未撤销刷新令牌会话，返回撤销条数（供停用/删除用户或“踢下线”复用）。

    调用方负责提交事务。
    """
    current = now or datetime.now(UTC)
    result = await session.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=current)
    )
    return int(result.rowcount or 0)


async def resolve_access_user(
    session: AsyncSession,
    *,
    access_token: str | None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> AppUser | None:
    """校验访问令牌并按主键查库返回启用用户；令牌缺失/无效/过期/用户停用返回 None。"""
    cfg_settings = settings or get_settings()
    if not access_token:
        return None
    try:
        claims = decode_access_token(
            access_token,
            secret=cfg_settings.jwt_secret,
            now=now,
        )
    except TokenInvalidError:
        return None
    user = await session.get(AppUser, claims.user_id)
    if user is None or not user.is_active:
        return None
    return user
