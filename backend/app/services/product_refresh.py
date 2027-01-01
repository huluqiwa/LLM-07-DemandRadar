"""DR-046 产品元数据刷新：iTunes lookup 批量更新评分/评分数/版本。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.appstore import lookup_products
from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.models.catalog import Product
from app.models.tasks import TaskRun
from app.services.products import product_fields_from_lookup

logger = logging.getLogger(__name__)

TASK_REFRESH = "refresh_products"
SOURCE_REFRESH = "itunes_lookup"


@dataclass(slots=True)
class ProductRefreshSummary:
    """一次产品刷新结果。"""

    task_run_id: int
    status: str
    products_total: int
    products_updated: int
    products_failed: int
    products_unchanged: int = 0
    products_empty: int = 0


async def refresh_products(
    session: AsyncSession,
    *,
    client: Any,
    batch_size: int = 50,
    trace_id: str | None = None,
) -> ProductRefreshSummary:
    """批量刷新启用产品的评分/评分数/版本字段；失败按批次降级，不阻断主流程。"""
    cfg = get_collector_config().appstore
    products = list(
        (
            await session.execute(
                select(Product)
                .where(Product.collect_enabled.is_(True), Product.is_active.is_(True))
                .order_by(Product.id)
            )
        )
        .scalars()
        .all()
    )
    run = TaskRun(
        task_name=TASK_REFRESH, source=SOURCE_REFRESH, trace_id=trace_id, status="running"
    )
    session.add(run)
    await session.flush()
    run_id = int(run.id)
    await session.commit()

    updated = 0
    unchanged = 0
    empty = 0
    failed_batches = 0
    failed_products = 0
    batch_size = max(1, int(batch_size))
    try:
        for start in range(0, len(products), batch_size):
            batch = products[start : start + batch_size]
            track_ids = [int(product.itunes_track_id) for product in batch]
            try:
                results = await lookup_products(client, track_ids, cfg)
            except FetchError as exc:
                failed_batches += 1
                failed_products += len(batch)
                logger.warning("refresh products batch failed: %s", exc)
                continue
            by_track: dict[int, dict[str, Any]] = {}
            for item in results:
                track_value = item.get("trackId")
                if isinstance(track_value, int | float):
                    by_track[int(track_value)] = item
            for product in batch:
                lookup_item = by_track.get(int(product.itunes_track_id))
                if lookup_item is None:
                    failed_products += 1
                    continue
                fields = product_fields_from_lookup(lookup_item)
                # lookup 缺字段时保留旧值，避免一次异常响应把评分/版本清空。
                refreshable = (
                    ("avg_rating", "avg_rating"),
                    ("rating_count", "rating_count"),
                    ("current_version", "current_version"),
                    ("version_date", "version_date"),
                )
                usable = any(
                    fields.get(key) is not None
                    for key in (*[key for key, _ in refreshable], "bundle_id", "seller")
                )
                if not usable:
                    # 只返回 trackId/名称等无法刷新的字段，按失败计，别让页面以为已更新。
                    empty += 1
                    failed_products += 1
                    continue
                changed = False
                for key, attr in refreshable:
                    value = fields.get(key)
                    if value is not None and getattr(product, attr) != value:
                        setattr(product, attr, value)
                        changed = True
                if product.bundle_id is None and fields.get("bundle_id") is not None:
                    product.bundle_id = fields.get("bundle_id")
                    changed = True
                if product.seller is None and fields.get("seller") is not None:
                    product.seller = fields.get("seller")
                    changed = True
                product.last_checked_at = datetime.now(UTC)
                if changed:
                    updated += 1
                else:
                    unchanged += 1
            await session.commit()
    except Exception as exc:
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.added_count = 0
        run.error_message = f"interrupted: {exc!r}"[:2000]
        await session.commit()
        raise

    if failed_products == 0:
        status = "success"
    elif updated == 0 and products:
        status = "degraded"
    else:
        status = "partial"
    run.status = status
    run.finished_at = datetime.now(UTC)
    # 刷新只更新既有产品，不新增记录，added_count 固定 0；更新量见 error_message 详情。
    run.added_count = 0
    run.error_message = json.dumps(
        {
            "products_total": len(products),
            "products_updated": updated,
            "products_unchanged": unchanged,
            "products_empty": empty,
            "products_failed": failed_products,
            "failed_batches": failed_batches,
        },
        ensure_ascii=False,
    )
    await session.commit()
    return ProductRefreshSummary(
        task_run_id=run_id,
        status=status,
        products_total=len(products),
        products_updated=updated,
        products_failed=failed_products,
        products_unchanged=unchanged,
        products_empty=empty,
    )
