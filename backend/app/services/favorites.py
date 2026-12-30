"""收藏需求卡服务（DR-042）：唯一键幂等、只允许已发布簇、取消与查询。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.feedback_config import FeedbackConfig, get_feedback_config
from app.models.theme import Cluster
from app.models.users import Favorite
from app.text_validation import has_unsafe_chars

_IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]+")


class FavoriteError(Exception):
    """收藏业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"
    default_message: str = "收藏请求不合法"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class FavoriteInputError(FavoriteError):
    """幂等键或请求参数不合法。"""

    status_code = 422
    code = "invalid_request"
    default_message = "收藏请求不合法"


class FavoriteClusterNotFoundError(FavoriteError):
    """需求簇不存在或不可被收藏（草稿/归档同样按不存在处理，不暴露草稿）。"""

    status_code = 404
    code = "not_found"
    default_message = "需求簇不存在"


@dataclass(frozen=True, slots=True)
class FavoriteOutcome:
    """收藏写入结果（新建或幂等命中同一行）。"""

    cluster_id: int
    created_at: datetime


def validate_idempotency_key(raw: str | None, config: FeedbackConfig | None = None) -> str:
    """校验客户端幂等键：长度在配置范围内，只允许安全字符。

    参数:
        raw: 请求头 Idempotency-Key 原值。
        config: 可选配置覆盖（测试用）。
    异常:
        FavoriteInputError: 缺失、长度越界或含非法字符。
    """
    cfg = config or get_feedback_config()
    key = (raw or "").strip()
    if not (cfg.idempotency_key_min <= len(key) <= cfg.idempotency_key_max):
        raise FavoriteInputError("幂等键缺失或长度不合法")
    if has_unsafe_chars(key) or not _IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise FavoriteInputError("幂等键包含非法字符")
    return key


async def _cluster_is_published(session: AsyncSession, cluster_id: int) -> bool:
    """判断需求簇是否存在且已发布。"""
    stmt = select(Cluster.id).where(Cluster.id == cluster_id, Cluster.status == "published")
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def create_favorite(
    session: AsyncSession,
    *,
    user_id: int,
    cluster_id: int,
    idempotency_key: str | None,
    config: FeedbackConfig | None = None,
) -> FavoriteOutcome:
    """收藏已发布需求簇；同一用户同一簇只保留一行，重复/并发冲突返回同一结果。

    参数:
        session: 数据库会话。
        user_id: 当前用户主键。
        cluster_id: 需求簇主键。
        idempotency_key: 请求头 Idempotency-Key。
        config: 可选配置覆盖（测试用）。
    异常:
        FavoriteInputError: 幂等键不合法。
        FavoriteClusterNotFoundError: 簇不存在或不是已发布状态。
    """
    validate_idempotency_key(idempotency_key, config)
    if not await _cluster_is_published(session, cluster_id):
        raise FavoriteClusterNotFoundError()
    favorite = Favorite(user_id=user_id, cluster_id=cluster_id)
    session.add(favorite)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
    except Exception:
        await session.rollback()
        raise
    row = (
        await session.execute(
            select(Favorite.created_at).where(
                Favorite.user_id == user_id, Favorite.cluster_id == cluster_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise FavoriteClusterNotFoundError()
    return FavoriteOutcome(cluster_id=cluster_id, created_at=row)


async def delete_favorite(session: AsyncSession, *, user_id: int, cluster_id: int) -> None:
    """取消收藏（自然幂等：未收藏也成功，不暴露簇状态）。"""
    await session.execute(
        delete(Favorite).where(Favorite.user_id == user_id, Favorite.cluster_id == cluster_id)
    )
    await session.commit()


async def list_favorite_cluster_ids(session: AsyncSession, *, user_id: int) -> list[int]:
    """返回当前用户收藏的已发布簇 ID（按收藏时间倒序）。"""
    stmt = (
        select(Favorite.cluster_id)
        .join(Cluster, Cluster.id == Favorite.cluster_id)
        .where(Favorite.user_id == user_id, Cluster.status == "published")
        .order_by(Favorite.created_at.desc(), Favorite.id.desc())
    )
    return [int(row[0]) for row in (await session.execute(stmt)).all()]
