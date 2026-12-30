"""反馈候选池服务（DR-042）：内容校验、目标可达性、按用户命名空间的幂等写入与后台列表。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.feedback_config import FeedbackConfig, get_feedback_config
from app.models.catalog import Product
from app.models.theme import Cluster
from app.models.users import Feedback
from app.text_validation import has_unsafe_chars, has_unsafe_multiline_chars

_IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]+")
_ALLOWED_TARGET_TYPES = frozenset({"cluster", "product", "general"})


class FeedbackError(Exception):
    """反馈业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"
    default_message: str = "反馈请求不合法"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class FeedbackInputError(FeedbackError):
    """请求字段、幂等键或内容不合法。"""

    status_code = 422
    code = "invalid_request"
    default_message = "反馈请求不合法"


class FeedbackTargetNotFoundError(FeedbackError):
    """反馈目标不存在或不可达（草稿/归档簇、停用产品按不存在处理）。"""

    status_code = 404
    code = "not_found"
    default_message = "反馈目标不存在"


class FeedbackConflictError(FeedbackError):
    """同一幂等键对应的反馈内容不同。"""

    status_code = 409
    code = "idempotency_conflict"
    default_message = "同一请求标识已用于不同内容"


@dataclass(frozen=True, slots=True)
class FeedbackOutcome:
    """反馈写入结果；created=False 表示幂等命中已有行。"""

    feedback_id: int
    status: str
    created: bool


@dataclass(frozen=True, slots=True)
class AdminFeedbackRow:
    """后台待处理反馈列表行。"""

    id: int
    target_type: str
    target_id: int | None
    content: str
    status: str
    created_at: datetime


def validate_feedback_idempotency_key(raw: str | None, config: FeedbackConfig | None = None) -> str:
    """校验反馈幂等键：长度在配置范围内且只含安全字符。

    参数:
        raw: 请求头 Idempotency-Key 原值。
        config: 可选配置覆盖（测试用）。
    异常:
        FeedbackInputError: 缺失、长度越界或含非法字符。
    """
    cfg = config or get_feedback_config()
    key = (raw or "").strip()
    if not (cfg.idempotency_key_min <= len(key) <= cfg.idempotency_key_max):
        raise FeedbackInputError("幂等键缺失或长度不合法")
    if has_unsafe_chars(key) or not _IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise FeedbackInputError("幂等键包含非法字符")
    return key


def validate_feedback_content(raw: str, config: FeedbackConfig | None = None) -> str:
    """trim 后校验反馈正文长度与安全字符。

    参数:
        raw: 请求体 content。
        config: 可选配置覆盖（测试用）。
    异常:
        FeedbackInputError: 空白、超长或含控制字符/双向控制符/标签字符。
    """
    cfg = config or get_feedback_config()
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = normalized.strip()
    if len(text) < cfg.feedback_min_chars or not text:
        raise FeedbackInputError("反馈内容不能为空")
    if len(text) > cfg.feedback_max_chars:
        raise FeedbackInputError(f"反馈内容不能超过 {cfg.feedback_max_chars} 字")
    if has_unsafe_multiline_chars(text):
        raise FeedbackInputError("反馈内容包含非法字符")
    return text


def stored_feedback_key(user_id: int, client_key: str) -> str:
    """登录用户反馈在库内的幂等键（按用户命名空间隔离，避免与游客纠错/其他用户冲突）。"""
    return f"user:{user_id}:{client_key}"


async def _validate_target(
    session: AsyncSession, target_type: str, target_id: int | None
) -> int | None:
    """校验反馈目标可达性并返回规范化后的 target_id。"""
    if target_type not in _ALLOWED_TARGET_TYPES:
        raise FeedbackInputError("反馈目标类型不合法")
    if target_type == "general":
        if target_id is not None:
            raise FeedbackInputError("通用反馈不需要目标编号")
        return None
    if target_id is None:
        raise FeedbackInputError("缺少反馈目标编号")
    if target_type == "cluster":
        row = (
            await session.execute(
                select(Cluster.id).where(Cluster.id == target_id, Cluster.status == "published")
            )
        ).scalar_one_or_none()
    else:
        row = (
            await session.execute(
                select(Product.id).where(Product.id == target_id, Product.is_active.is_(True))
            )
        ).scalar_one_or_none()
    if row is None:
        raise FeedbackTargetNotFoundError()
    return int(row)


async def create_feedback(
    session: AsyncSession,
    *,
    user_id: int,
    target_type: str,
    target_id: int | None,
    content: str,
    idempotency_key: str | None,
    config: FeedbackConfig | None = None,
) -> FeedbackOutcome:
    """写入登录用户反馈（pending）；同用户同键同内容重放返回原记录，不同内容 409。

    参数:
        session: 数据库会话。
        user_id: 当前用户主键。
        target_type: cluster / product / general。
        target_id: 目标主键（general 必须为空）。
        content: 原始反馈正文（服务内 trim 与校验）。
        idempotency_key: 请求头 Idempotency-Key。
        config: 可选配置覆盖（测试用）。
    异常:
        FeedbackInputError: 字段/内容/幂等键不合法。
        FeedbackTargetNotFoundError: 目标不存在或不可达。
        FeedbackConflictError: 同键已用于不同内容。
    """
    cfg = config or get_feedback_config()
    client_key = validate_feedback_idempotency_key(idempotency_key, cfg)
    text = validate_feedback_content(content, cfg)
    normalized_target_id = await _validate_target(session, target_type, target_id)
    stored_key = stored_feedback_key(user_id, client_key)

    existing = (
        await session.execute(select(Feedback).where(Feedback.idempotency_key == stored_key))
    ).scalar_one_or_none()
    if existing is not None:
        if (
            existing.user_id == user_id
            and existing.target_type == target_type
            and existing.target_id == normalized_target_id
            and existing.content == text
        ):
            return FeedbackOutcome(
                feedback_id=int(existing.id), status=str(existing.status), created=False
            )
        raise FeedbackConflictError()

    feedback = Feedback(
        user_id=user_id,
        target_type=target_type,
        target_id=normalized_target_id,
        content=text,
        idempotency_key=stored_key,
        status="pending",
    )
    session.add(feedback)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        existing = (
            await session.execute(select(Feedback).where(Feedback.idempotency_key == stored_key))
        ).scalar_one_or_none()
        if existing is None:
            raise FeedbackInputError("反馈请求不合法") from exc
        if (
            existing.user_id == user_id
            and existing.target_type == target_type
            and existing.target_id == normalized_target_id
            and existing.content == text
        ):
            return FeedbackOutcome(
                feedback_id=int(existing.id), status=str(existing.status), created=False
            )
        raise FeedbackConflictError() from exc
    except Exception:
        await session.rollback()
        raise
    feedback_id = int(feedback.id)
    status_value = str(feedback.status)
    return FeedbackOutcome(feedback_id=feedback_id, status=status_value, created=True)


async def list_pending_feedback(
    session: AsyncSession, *, limit: int
) -> tuple[list[AdminFeedbackRow], int]:
    """按创建时间倒序返回待处理反馈与总数（后台列表用，不含用户标识）。

    参数:
        session: 数据库会话。
        limit: 返回条数上限（由调用方按配置校验）。
    """
    total = int(
        (
            await session.execute(
                select(func.count(Feedback.id)).where(Feedback.status == "pending")
            )
        ).scalar_one()
    )
    stmt = (
        select(
            Feedback.id,
            Feedback.target_type,
            Feedback.target_id,
            Feedback.content,
            Feedback.status,
            Feedback.created_at,
        )
        .where(Feedback.status == "pending")
        .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        .limit(limit)
    )
    rows = [
        AdminFeedbackRow(
            id=int(row.id),
            target_type=str(row.target_type),
            target_id=int(row.target_id) if row.target_id is not None else None,
            content=str(row.content),
            status=str(row.status),
            created_at=row.created_at,
        )
        for row in (await session.execute(stmt)).all()
    ]
    return rows, total
