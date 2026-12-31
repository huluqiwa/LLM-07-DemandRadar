"""DR-045 手动补跑（backfill）：启动、后台执行与 stale 恢复。

补跑仅开放给已实现的 `appstore_review` 采集源：按目标业务日过滤 RSS 条目，
写入 `raw_review(env='backfill')`，只归一化本批 raw 为 `evidence(env='backfill')`；
不修改 live `task_state` 游标/失败计数，也不计入更新日志的「本次新增」。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.collector.base import ReviewSource
from app.collector.config import get_collector_config
from app.config import get_settings
from app.db import get_session_factory
from app.models.catalog import Product
from app.models.tasks import TaskRun, TaskState
from app.services.collection import TASK_NAME_BACKFILL, collect_appstore_reviews
from app.services.evidence import normalize_backfill_raw_ids
from app.tasks_config import ALLOWED_RERUN_SOURCE, TasksConfig, get_tasks_config

logger = logging.getLogger("demand_radar.backfill")

_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class BackfillError(Exception):
    """补跑业务错误基类。"""

    status_code: int = 422
    code: str = "invalid_request"

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None):
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code
        super().__init__(message)


class BackfillUnsupportedError(BackfillError):
    """该 source 未开放手动补跑。"""

    status_code = 422
    code = "rerun_not_supported"


class BackfillConflictError(BackfillError):
    """同源同日期已有 running 补跑。"""

    status_code = 409
    code = "backfill_in_progress"


class BackfillInputError(BackfillError):
    """日期等输入不合法。"""


def parse_backfill_date(raw: str, *, today: date | None = None) -> date:
    """严格解析 YYYY-MM-DD 并拒绝未来日期（业务时区今天）。"""
    text = (raw or "").strip()
    if not _DATE_PATTERN.fullmatch(text):
        raise BackfillInputError("日期格式需为 YYYY-MM-DD")
    try:
        target = date.fromisoformat(text)
    except ValueError as exc:
        raise BackfillInputError("日期不合法") from exc
    settings = get_settings()
    current = today or datetime.now(ZoneInfo(settings.tz)).date()
    if target > current:
        raise BackfillInputError("不能补跑未来日期")
    return target


async def recover_stale_backfill_runs(
    session: AsyncSession, *, config: TasksConfig | None = None, now: datetime | None = None
) -> int:
    """把超时仍为 running 的 backfill 任务标 failed，解除同日期重复补跑阻塞。"""
    cfg = config or get_tasks_config()
    current = now or datetime.now(UTC)
    threshold = current - timedelta(minutes=cfg.backfill_stale_minutes)
    stmt = (
        update(TaskRun)
        .where(
            TaskRun.env == "backfill",
            TaskRun.status == "running",
            TaskRun.started_at < threshold,
        )
        .values(
            status="failed",
            finished_at=current,
            error_message="stale_running",
        )
        .returning(TaskRun.id)
    )
    rows = (await session.execute(stmt)).all()
    if rows:
        await session.commit()
        logger.warning("recovered stale backfill runs count=%d", len(rows))
    return len(rows)


async def start_backfill(
    session: AsyncSession,
    *,
    source: str,
    target_date: date,
    config: TasksConfig | None = None,
) -> int:
    """校验并创建 running 的 backfill task_run，返回 task_run_id（不执行采集）。"""
    cfg = config or get_tasks_config()
    if source != ALLOWED_RERUN_SOURCE or not any(
        task.rerun_enabled and task.source == source for task in cfg.monitor_tasks
    ):
        raise BackfillUnsupportedError("该任务未开放手动补跑")
    await recover_stale_backfill_runs(session, config=cfg)
    run = TaskRun(
        task_name=TASK_NAME_BACKFILL,
        source=source,
        env="backfill",
        target_date=target_date,
        status="running",
    )
    session.add(run)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise BackfillConflictError("该日期已有补跑任务正在执行") from exc
    return int(run.id)


def create_review_source() -> ReviewSource:
    """构造真实 App Store 评论源（测试可 monkeypatch 本函数）。"""
    from app.collector.appstore import AppStoreReviewSource

    return AppStoreReviewSource(get_collector_config().appstore, tz_name=get_settings().tz)


def create_http_client(timeout_seconds: float) -> httpx.AsyncClient:
    """构造补跑用 HTTP 客户端（测试可 monkeypatch 本函数）。"""
    return httpx.AsyncClient(timeout=timeout_seconds)


async def _mark_failed(task_run_id: int, target_date: date, exc: Exception) -> None:
    """异常兜底：把任务强制标 failed（包括归一化失败时已先写成 success 的情况）。"""
    try:
        async with get_session_factory()() as session:
            run = await session.get(TaskRun, task_run_id)
            if run is not None and run.status != "failed":
                run.status = "failed"
                run.finished_at = datetime.now(UTC)
                run.error_message = json.dumps(
                    {"target_date": target_date.isoformat(), "error": type(exc).__name__},
                    ensure_ascii=False,
                )[:2000]
                await session.commit()
    except Exception as mark_exc:  # noqa: BLE001 - 兜底标记失败不影响日志
        logger.warning("mark backfill failed error=%s", type(mark_exc).__name__)


async def run_backfill_job(
    task_run_id: int,
    target_date: date,
    *,
    source: ReviewSource | None = None,
    client: Any | None = None,
) -> None:
    """后台执行一次 backfill：采集目标日 → 只归一化本批 raw → 更新任务详情/覆盖区间。"""
    http_client = client
    own_client = False
    try:
        if source is None:
            source = create_review_source()
        if http_client is None:
            timeout = get_collector_config().appstore.request_timeout_seconds
            http_client = create_http_client(timeout)
            own_client = True
        async with get_session_factory()() as session:
            summary = await collect_appstore_reviews(
                session,
                source,
                client=http_client,
                env="backfill",
                target_date=target_date,
                task_run_id=task_run_id,
            )
            normalized = await normalize_backfill_raw_ids(session, summary.raw_ids)
            state = (
                await session.execute(select(TaskState).where(TaskState.source == source.source))
            ).scalar_one_or_none()
            if state is not None:
                coverage = (
                    await session.execute(
                        select(
                            func.min(Product.coverage_start), func.max(Product.coverage_end)
                        ).where(Product.collect_enabled.is_(True), Product.is_active.is_(True))
                    )
                ).one()
                state.coverage_start, state.coverage_end = coverage[0], coverage[1]
            run = await session.get(TaskRun, task_run_id)
            if run is not None:
                detail: dict[str, Any] = {
                    "target_date": target_date.isoformat(),
                    "raw_added": summary.added_count,
                    "evidence_created": normalized.created,
                    "evidence_merged": normalized.merged_duplicates,
                    "evidence_skipped": normalized.skipped,
                }
                if run.error_message:
                    try:
                        parsed = json.loads(run.error_message)
                    except (ValueError, TypeError):
                        parsed = None
                    if isinstance(parsed, dict) and parsed:
                        detail = {"issues": parsed, **detail}
                run.error_message = json.dumps(detail, ensure_ascii=False)[:2000]
                await session.commit()
    except asyncio.CancelledError:
        await _mark_failed(task_run_id, target_date, RuntimeError("cancelled"))
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务失败只标记任务，不抛给调用方
        logger.warning("backfill job failed task_run_id=%s err=%s", task_run_id, type(exc).__name__)
        await _mark_failed(task_run_id, target_date, exc)
    finally:
        if own_client and http_client is not None:
            await http_client.aclose()
