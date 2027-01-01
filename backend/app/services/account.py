"""用户删除服务（DR-042）：密码确认、事务内清除关联数据、写无个人标识删除记录。"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_account_deletion_record, write_audit_event
from app.auth_config import AuthConfig, get_auth_config
from app.auth_tokens import verify_password
from app.models.users import AppUser, Favorite, Feedback, UserSession, Watch, WatchKeyword
from app.services.auth import (
    AccountLockedError,
    InvalidCredentialsError,
    UnauthorizedError,
)


class AdminAccountDeleteForbiddenError(Exception):
    """管理员用户禁止自助删除（避免后台失联，需由 CLI/负责人处理）。"""

    status_code = 403
    code = "admin_account_delete_forbidden"
    message = "管理员用户不能自助删除"


@dataclass(frozen=True, slots=True)
class AccountDeletionOutcome:
    """用户删除结果计数（写入删除记录，不含个人标识）。"""

    favorites_deleted: int
    feedback_deleted: int
    sessions_revoked: int
    watch_deleted: int


async def delete_account(
    session: AsyncSession,
    *,
    user: AppUser,
    password: str,
    config: AuthConfig | None = None,
    trace_id: str | None = None,
) -> AccountDeletionOutcome:
    """确认当前密码后删除普通用户及其收藏/反馈/会话/监控行，并写删除记录与审计。

    密码确认失败会走与登录一致的失败计数/锁定（5 次/15 分钟），并写审计事件；成功写
    `account_deleted` 审计（含 user_id，审计文件规则）和无个人标识的删除记录。

    参数:
        session: 数据库会话。
        user: 当前登录用户（由 require_active_user 按库加载）。
        password: 用户输入的当前密码。
        config: 可选配置覆盖（测试用）。
        trace_id: 请求追踪编号（审计用）。
    异常:
        AdminAccountDeleteForbiddenError: 管理员用户禁止自助删除。
        AccountLockedError: 密码确认已被锁定（429 + Retry-After）。
        InvalidCredentialsError: 当前密码不正确（不删除任何数据）。
    """
    cfg = config or get_auth_config()
    if user.role == "admin":
        raise AdminAccountDeleteForbiddenError()
    locked_user = await session.scalar(
        select(AppUser).where(AppUser.id == user.id).with_for_update()
    )
    if locked_user is None:
        raise UnauthorizedError()
    now = datetime.now(UTC)
    locked_until = locked_user.locked_until
    if locked_until is not None and locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=UTC)
    if locked_until is not None and locked_until > now:
        retry_after = max(1, math.ceil((locked_until - now).total_seconds()))
        write_audit_event(
            "account_delete_failure",
            result="locked",
            user_id=locked_user.id,
            role=locked_user.role,
            method="DELETE",
            path="/api/auth/account",
            reason="account_locked",
            trace_id=trace_id,
            config=cfg,
        )
        await session.rollback()
        raise AccountLockedError(retry_after)
    if locked_until is not None and locked_until <= now:
        locked_user.failed_login_count = 0
        locked_user.locked_until = None

    matched = await asyncio.to_thread(verify_password, password, locked_user.password_hash)
    if not matched:
        locked_user.failed_login_count = (locked_user.failed_login_count or 0) + 1
        locked_now = locked_user.failed_login_count >= cfg.max_failed_logins
        if locked_now:
            locked_user.locked_until = now + timedelta(minutes=cfg.lock_minutes)
        locked_user.updated_at = now
        await session.commit()
        write_audit_event(
            "account_delete_failure",
            result="denied",
            user_id=locked_user.id,
            role=locked_user.role,
            method="DELETE",
            path="/api/auth/account",
            reason="invalid_credentials",
            trace_id=trace_id,
            config=cfg,
        )
        if locked_now:
            write_audit_event(
                "account_delete_locked",
                result="locked",
                user_id=locked_user.id,
                role=locked_user.role,
                method="DELETE",
                path="/api/auth/account",
                reason="too_many_failures",
                trace_id=trace_id,
                config=cfg,
            )
        raise InvalidCredentialsError()

    try:
        favorites = (
            await session.execute(
                delete(Favorite)
                .where(Favorite.user_id == locked_user.id)
                .execution_options(synchronize_session=False)
            )
        ).rowcount or 0
        feedback_rows = (
            await session.execute(
                delete(Feedback)
                .where(Feedback.user_id == locked_user.id)
                .execution_options(synchronize_session=False)
            )
        ).rowcount or 0
        sessions = (
            await session.execute(
                delete(UserSession)
                .where(UserSession.user_id == locked_user.id)
                .execution_options(synchronize_session=False)
            )
        ).rowcount or 0
        watch_rows = (
            await session.execute(
                delete(Watch)
                .where(Watch.user_id == locked_user.id)
                .execution_options(synchronize_session=False)
            )
        ).rowcount or 0
        watch_keyword_rows = (
            await session.execute(
                delete(WatchKeyword)
                .where(WatchKeyword.user_id == locked_user.id)
                .execution_options(synchronize_session=False)
            )
        ).rowcount or 0
        watch_rows += watch_keyword_rows
        await session.execute(
            delete(AppUser)
            .where(AppUser.id == locked_user.id)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    outcome = AccountDeletionOutcome(
        favorites_deleted=int(favorites),
        feedback_deleted=int(feedback_rows),
        sessions_revoked=int(sessions),
        watch_deleted=int(watch_rows),
    )
    write_account_deletion_record(
        favorites_deleted=outcome.favorites_deleted,
        feedback_deleted=outcome.feedback_deleted,
        sessions_revoked=outcome.sessions_revoked,
        watch_deleted=outcome.watch_deleted,
        config=cfg,
    )
    write_audit_event(
        "account_deleted",
        result="success",
        user_id=int(user.id),
        role="user",
        method="DELETE",
        path="/api/auth/account",
        trace_id=trace_id,
        config=cfg,
    )
    return outcome
