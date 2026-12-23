"""evidence 写入的幂等封装（对应 DR-011 GWT-2）。

同一 `dedup_hash` 重复写入时：不抛 500、不产生重复行，返回 `created=False` 让调用方当"已存在"处理。
依赖 `evidence.dedup_hash` 的唯一约束，用 `ON CONFLICT DO NOTHING RETURNING id` 一次往返完成。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Evidence

#: 写入 evidence 必填的列（模型层由调用方保证；这里只做白名单校验，防止静默丢弃字段）。
REQUIRED_FIELDS = (
    "product_id",
    "source",
    "channel",
    "source_ref",
    "source_url",
    "body",
    "review_date",
    "dedup_hash",
)
ALLOWED_FIELDS = REQUIRED_FIELDS + (
    "author_hash",
    "rating",
    "summary_60",
    "lang",
    "published_raw",
    "app_version",
    "theme_id",
    "embedding",
    "env",
)


async def insert_evidence(session: AsyncSession, **values: Any) -> tuple[int | None, bool]:
    """幂等写入一条 evidence。

    参数:
        session: 异步数据库会话。
        **values: evidence 列值，必须包含 `REQUIRED_FIELDS`。

    返回:
        `(id, created)`。首次写入返回 `(新 id, True)`；`dedup_hash` 已存在时返回 `(None, False)`。

    异常:
        ValueError: 缺少必填字段或出现未知字段（属于调用方 bug，应当尽早暴露）。
    """
    missing = [f for f in REQUIRED_FIELDS if f not in values]
    if missing:
        raise ValueError("insert_evidence 缺少必填字段: " + ", ".join(missing))
    unknown = [k for k in values if k not in ALLOWED_FIELDS]
    if unknown:
        raise ValueError("insert_evidence 收到未知字段: " + ", ".join(unknown))

    stmt = (
        pg_insert(Evidence)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["dedup_hash"])
        .returning(Evidence.id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None, False
    return int(row[0]), True
