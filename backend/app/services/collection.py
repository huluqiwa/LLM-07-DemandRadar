"""App Store 评论采集编排（DR-012）。

一次 run 的流程：
1. 读启用产品（`collect_enabled=true` 且 `is_active=true`）；
2. 若 `task_state.cursor` 是同一天的未完成 run → 跳过已成功页（GWT-5）；
3. 逐产品逐页拉取：每页成功后写 `raw_review`（按 `(product_id, source_ref)` 去重）并推进游标
   （逐页 commit，保证进程中断后可续跑）；
4. 合并更新 `product.coverage_start/end`（GWT-1，只扩不缩）；
5. 结束写 `task_run`（success / partial / degraded）与 `task_state`
   （`last_success_at` / `fail_streak` / 源级 `coverage_*`），并清空游标。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.base import FetchError, ReviewSource
from app.models.catalog import Product
from app.models.tasks import TaskRun, TaskState
from app.repositories.raw_review import insert_raw_reviews

logger = logging.getLogger(__name__)

TASK_NAME = "collect_appstore_reviews"
TASK_NAME_BACKFILL = "backfill_appstore_reviews"
TASK_NAME_CATALOG = "catalog_backfill"


@dataclass(slots=True)
class RunSummary:
    """一次采集的结果摘要（返回给 CLI 与测试断言）。"""

    task_run_id: int
    status: str
    run_date: date
    added_count: int
    failed_pages: list[int] = field(default_factory=list)
    products_total: int = 0
    products_partial: int = 0
    products_failed: int = 0
    error_summary: dict[str, Any] = field(default_factory=dict)
    raw_ids: list[int] = field(default_factory=list)


async def _get_or_create_state(session: AsyncSession, source: str) -> TaskState:
    """取（或新建）某个采集源的 task_state 行。"""
    state = (
        await session.execute(select(TaskState).where(TaskState.source == source))
    ).scalar_one_or_none()
    if state is None:
        state = TaskState(source=source, cursor={})
        session.add(state)
        await session.flush()
    return state


def _resume_progress(state: TaskState, run_date: date) -> dict[str, dict[str, Any]]:
    """读同一天的进度；跨日视为新 run（返回空进度）。"""
    cursor = state.cursor if isinstance(state.cursor, dict) else {}
    if cursor.get("run_date") == run_date.isoformat():
        progress = cursor.get("progress")
        if isinstance(progress, dict):
            return progress
    empty: dict[str, dict[str, Any]] = {}
    return empty


def _set_cursor(state: TaskState, run_date: date, progress: dict[str, dict[str, Any]]) -> None:
    """整体替换游标（新 dict 触发 SQLAlchemy 脏检查）。"""
    state.cursor = {"run_date": run_date.isoformat(), "progress": progress}


def _merge_coverage(product: Product, dates: Sequence[date]) -> None:
    """把本页评论的业务日并入产品覆盖区间（只扩不缩）。"""
    if not dates:
        return
    new_start, new_end = min(dates), max(dates)
    product.coverage_start = (
        new_start if product.coverage_start is None else min(product.coverage_start, new_start)
    )
    product.coverage_end = (
        new_end if product.coverage_end is None else max(product.coverage_end, new_end)
    )


async def collect_appstore_reviews(
    session: AsyncSession,
    source: ReviewSource,
    *,
    client: Any,
    today: date | None = None,
    only_track_ids: Sequence[int] | None = None,
    env: str = "live",
    target_date: date | None = None,
    task_run_id: int | None = None,
    trace_id: str | None = None,
    standalone: bool = False,
    task_source: str | None = None,
) -> RunSummary:
    """执行一次 App Store 评论采集（live 或 backfill 指定业务日）。

    参数:
        session: 数据库会话；live 按页 commit；backfill 也按页 commit。
        source: 评论源实现（真实 AppStoreReviewSource 或测试 Fake）。
        client: httpx 异步客户端（原样传给 source.fetch_page）。
        today: 运行日（测试注入用）；默认取进程本地日期。
        only_track_ids: 冒烟用：只采这些 track_id。
        env: live / backfill；backfill 必须提供 target_date。
        target_date: backfill 目标业务日（只保留该业务日评论，遇到更旧页停止）。
        task_run_id: 可选的预创建 task_run id（后台补跑先落 running 再执行）。
        standalone: 单产品目录补采：不读写全局 task_state 游标，抓全部页。
    返回:
        RunSummary（task_run id / 状态 / 新增数 / 失败页 / 本次新增 raw_review ids）。
    异常:
        ValueError: env/target_date 组合非法。
        Exception: 运行中被中断时，先把 task_run 标 failed 并保留游标，再原样抛出。
    """
    if env not in ("live", "backfill"):
        raise ValueError("env 必须为 live 或 backfill")
    if env == "backfill" and target_date is None:
        raise ValueError("backfill 必须提供 target_date")
    if env == "live" and target_date is not None:
        raise ValueError("live 采集不能提供 target_date")
    if standalone and env != "live":
        raise ValueError("standalone 只支持 live")
    is_backfill = env == "backfill"
    run_date = target_date if is_backfill and target_date is not None else (today or date.today())
    query = (
        select(Product)
        .where(Product.collect_enabled.is_(True), Product.is_active.is_(True))
        .order_by(Product.id)
    )
    if only_track_ids:
        query = query.where(Product.itunes_track_id.in_(list(only_track_ids)))
    products = list((await session.execute(query)).scalars().all())

    state: TaskState | None = None
    progress: dict[str, dict[str, Any]] = {}
    if not is_backfill and not standalone:
        state = await _get_or_create_state(session, source.source)
        progress = _resume_progress(state, run_date)

    if task_run_id is not None:
        run = await session.get(TaskRun, task_run_id)
        if run is None:
            raise ValueError(f"task_run 不存在: {task_run_id}")
        run.task_name = (
            TASK_NAME_BACKFILL if is_backfill else TASK_NAME_CATALOG if standalone else TASK_NAME
        )
        run.source = task_source or source.source
        run.env = env
        run.target_date = target_date
        run.trace_id = trace_id
        run.status = "running"
    else:
        run = TaskRun(
            task_name=(
                TASK_NAME_BACKFILL
                if is_backfill
                else TASK_NAME_CATALOG
                if standalone
                else TASK_NAME
            ),
            source=task_source or source.source,
            env=env,
            target_date=target_date,
            trace_id=trace_id,
            status="running",
        )
        session.add(run)
    await session.flush()
    run_id = int(run.id)

    added_total = 0
    raw_ids: list[int] = []
    failed_pages: set[int] = set()
    products_partial = 0
    products_failed = 0
    issues: dict[str, Any] = {}

    try:
        for product in products:
            if standalone:
                attempted = succeeded = 0
                sp_failed: list[int] = []
                sp_error: str | None = None
                for page in range(1, source.max_pages + 1):
                    if attempted > 0 and source.request_interval_seconds > 0:
                        await asyncio.sleep(source.request_interval_seconds)
                    attempted += 1
                    try:
                        page_result = await source.fetch_page(client, product, page)
                    except FetchError as exc:
                        sp_failed.append(page)
                        failed_pages.add(page)
                        sp_error = str(exc)
                        logger.warning(
                            "catalog backfill failed: track_id=%s page=%s: %s",
                            product.itunes_track_id,
                            page,
                            exc,
                        )
                        continue
                    succeeded += 1
                    items = page_result.items
                    if items:
                        added_total += await insert_raw_reviews(
                            session,
                            product_id=product.id,
                            items=items,
                            env="live",
                            inserted_ids=raw_ids,
                        )
                        _merge_coverage(product, [item.review_date for item in items])
                    await session.commit()
                    if not items:
                        break
                if attempted > 0:
                    if succeeded == 0:
                        products_failed += 1
                        issues[str(product.id)] = {
                            "track_id": product.itunes_track_id,
                            "status": "failed",
                            "failed_pages": sp_failed,
                            "error": sp_error,
                        }
                    elif sp_failed:
                        products_partial += 1
                        issues[str(product.id)] = {
                            "track_id": product.itunes_track_id,
                            "status": "partial",
                            "failed_pages": sp_failed,
                            "error": sp_error,
                        }
                continue
            if is_backfill:
                attempted = succeeded = 0
                p_failed: list[int] = []
                p_error: str | None = None
                for page in range(1, source.max_pages + 1):
                    if attempted > 0 and source.request_interval_seconds > 0:
                        await asyncio.sleep(source.request_interval_seconds)
                    attempted += 1
                    try:
                        page_result = await source.fetch_page(client, product, page)
                    except FetchError as exc:
                        p_failed.append(page)
                        failed_pages.add(page)
                        p_error = str(exc)
                        logger.warning(
                            "backfill failed: track_id=%s page=%s: %s",
                            product.itunes_track_id,
                            page,
                            exc,
                        )
                        continue
                    succeeded += 1
                    items = page_result.items
                    target_items = [item for item in items if item.review_date == target_date]
                    if target_items:
                        added_total += await insert_raw_reviews(
                            session,
                            product_id=product.id,
                            items=target_items,
                            env="backfill",
                            inserted_ids=raw_ids,
                        )
                        _merge_coverage(product, [item.review_date for item in target_items])
                    await session.commit()
                    if not items:
                        break
                    if target_date is not None and any(
                        item.review_date < target_date for item in items
                    ):
                        break
                if attempted > 0:
                    if succeeded == 0:
                        products_failed += 1
                        issues[str(product.id)] = {
                            "track_id": product.itunes_track_id,
                            "status": "failed",
                            "failed_pages": p_failed,
                            "error": p_error,
                        }
                    elif p_failed:
                        products_partial += 1
                        issues[str(product.id)] = {
                            "track_id": product.itunes_track_id,
                            "status": "partial",
                            "failed_pages": p_failed,
                            "error": p_error,
                        }
                continue

            assert state is not None
            key = str(product.id)
            entry_progress = progress.get(key)
            if not isinstance(entry_progress, dict):
                entry_progress = {"pages_done": [], "finished": False}
                progress[key] = entry_progress
            pages_done: list[int] = [int(p) for p in entry_progress.get("pages_done", [])]
            entry_progress["pages_done"] = pages_done
            if entry_progress.get("finished"):
                continue

            attempted = 0
            succeeded = 0
            p_failed = []
            p_error = None
            for page in range(1, source.max_pages + 1):
                if page in pages_done:
                    continue
                if attempted > 0 and source.request_interval_seconds > 0:
                    await asyncio.sleep(source.request_interval_seconds)
                attempted += 1
                try:
                    page_result = await source.fetch_page(client, product, page)
                except FetchError as exc:
                    p_failed.append(page)
                    failed_pages.add(page)
                    p_error = str(exc)
                    logger.warning(
                        "collect failed: track_id=%s page=%s: %s",
                        product.itunes_track_id,
                        page,
                        exc,
                    )
                    continue
                succeeded += 1
                items = page_result.items
                if items:
                    added_total += await insert_raw_reviews(
                        session,
                        product_id=product.id,
                        items=items,
                        env="live",
                        inserted_ids=raw_ids,
                    )
                    _merge_coverage(product, [item.review_date for item in items])
                pages_done.append(page)
                if not items:
                    entry_progress["finished"] = True
                _set_cursor(state, run_date, progress)
                await session.commit()
                if entry_progress["finished"]:
                    break
            else:
                if len(pages_done) >= source.max_pages:
                    entry_progress["finished"] = True

            if attempted > 0:
                if succeeded == 0:
                    products_failed += 1
                    issues[key] = {
                        "track_id": product.itunes_track_id,
                        "status": "failed",
                        "failed_pages": p_failed,
                        "error": p_error,
                    }
                elif p_failed:
                    products_partial += 1
                    issues[key] = {
                        "track_id": product.itunes_track_id,
                        "status": "partial",
                        "failed_pages": p_failed,
                        "error": p_error,
                    }
            _set_cursor(state, run_date, progress)
            await session.commit()
    except Exception as exc:
        run.status = "failed"
        run.finished_at = datetime.now(UTC)
        run.failed_pages = sorted(failed_pages)
        run.error_message = f"interrupted: {exc!r}"[:2000]
        if state is not None:
            state.fail_streak = (state.fail_streak or 0) + 1
        await session.commit()
        raise

    now = datetime.now(UTC)
    if products_failed > 0:
        run_status = "degraded"
    elif products_partial > 0:
        run_status = "partial"
    else:
        run_status = "success"

    run.status = run_status
    run.finished_at = now
    run.added_count = added_total
    run.failed_pages = sorted(failed_pages)
    run.error_message = json.dumps(issues, ensure_ascii=False) if issues else None

    if state is not None:
        if run_status == "success":
            state.fail_streak = 0
        elif run_status == "degraded":
            state.fail_streak = (state.fail_streak or 0) + 1
        if run_status in ("success", "partial"):
            state.last_success_at = now
        coverage = (
            await session.execute(
                select(func.min(Product.coverage_start), func.max(Product.coverage_end)).where(
                    Product.collect_enabled.is_(True), Product.is_active.is_(True)
                )
            )
        ).one()
        state.coverage_start, state.coverage_end = coverage[0], coverage[1]
        state.cursor = {}
    await session.commit()

    return RunSummary(
        task_run_id=run_id,
        status=run_status,
        run_date=run_date,
        added_count=added_total,
        failed_pages=sorted(failed_pages),
        products_total=len(products),
        products_partial=products_partial,
        products_failed=products_failed,
        error_summary=issues,
        raw_ids=raw_ids,
    )
