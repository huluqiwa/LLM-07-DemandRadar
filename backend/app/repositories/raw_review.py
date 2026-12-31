"""raw_review 写入仓储。

原始层只追加：同一 `(product_id, source_ref)` 的重复写入被唯一约束忽略（`ON CONFLICT DO NOTHING`），
返回**新增**条数供 `task_run.added_count` 使用（GWT-2）。
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.base import RawReviewItem
from app.models.catalog import RawReview


async def insert_raw_reviews(
    session: AsyncSession,
    *,
    product_id: int,
    items: Iterable[RawReviewItem],
    env: str = "live",
    inserted_ids: list[int] | None = None,
) -> int:
    """批量写入某产品的原始评论，返回新增条数（已存在的跳过）。

    参数:
        session: 数据库会话（不 commit，由调用方控制事务）。
        product_id: 产品主键。
        items: 一次抓取得到的评论条目（同一批内重复的 `source_ref` 只保留一条）。
        env: live / backfill（写入 raw_review.env）。
        inserted_ids: 可选列表；传入时把本次新增的 raw_review.id 追加进去。
    返回:
        实际新增的行数。
    """
    deduped: dict[str, dict[str, object]] = {}
    for item in items:
        deduped.setdefault(
            item.source_ref,
            {
                "product_id": product_id,
                "source_ref": item.source_ref,
                "payload": item.payload,
                "env": env,
            },
        )
    if not deduped:
        return 0
    stmt = (
        pg_insert(RawReview)
        .values(list(deduped.values()))
        .on_conflict_do_nothing(index_elements=["product_id", "source_ref"])
        .returning(RawReview.id)
    )
    result = await session.execute(stmt)
    rows = result.all()
    if inserted_ids is not None:
        inserted_ids.extend(int(row[0]) for row in rows)
    return len(rows)
