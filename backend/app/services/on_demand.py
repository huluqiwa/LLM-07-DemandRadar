"""DR-051 按词异步补采：iTunes 搜索 + 公开评论 RSS → 临时摘要（不写核心表）。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.collector.appstore import AppStoreReviewSource
from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.config import get_settings
from app.db import get_session_factory
from app.live_probe_config import get_live_probe_config
from app.models.tasks import TaskRun
from app.models.users import AppUser, OnDemandItem, OnDemandJob
from app.on_demand_config import OnDemandConfig, get_on_demand_config
from app.services.catalog import search_apps
from app.services.live_probe import LiveProbeInputError, validate_live_query

logger = logging.getLogger(__name__)

TASK_ON_DEMAND = "on_demand_collect"
ON_DEMAND_SOURCE = "on_demand"
_LOCAL_TASKS: set[asyncio.Task[Any]] = set()


class OnDemandError(Exception):
    """补采业务错误。"""

    status_code: int = 422
    code: str = "invalid_request"
    default_message: str = "补采请求不合法"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class OnDemandNotFoundError(OnDemandError):
    status_code = 404
    code = "not_found"
    default_message = "补采任务不存在"


class OnDemandLimitError(OnDemandError):
    status_code = 429
    code = "on_demand_limit"
    default_message = "补采任务过于频繁，请稍后再试"


class OnDemandDisabledError(OnDemandError):
    status_code = 503
    code = "on_demand_disabled"
    default_message = "按词补采暂未开放"


@dataclass(frozen=True, slots=True)
class OnDemandItemRow:
    id: int
    track_id: int
    product_name: str
    source_url: str
    rating: int | None
    review_date: date
    summary_60: str


@dataclass(frozen=True, slots=True)
class OnDemandJobRow:
    id: int
    keyword: str
    status: str
    item_count: int
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime
    items: list[OnDemandItemRow] = field(default_factory=list)


def _day_start() -> datetime:
    tz = ZoneInfo(get_settings().tz)
    now = datetime.now(tz)
    return datetime.combine(now.date(), time.min, tzinfo=tz)


def _label(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if isinstance(value, dict):
        value = value.get("label")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _rating(payload: dict[str, Any]) -> int | None:
    raw = _label(payload, "im:rating")
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if 1 <= value <= 5 else None


def _normalize_summary(content: str, max_chars: int) -> str:
    """摘要硬上限 60 字（AGENTS §3.6），配置只能更短。"""
    return " ".join(content.split())[: min(max_chars, 60)]


def _safe_view_url(app: dict[str, Any], country: str, track_id: int) -> str:
    """只接受 http(s) 外部链接；异常 view_url 回落 App Store 详情页。"""
    candidate = app.get("view_url")
    if isinstance(candidate, str) and candidate.startswith(("https://", "http://")):
        return candidate
    return f"https://apps.apple.com/{country}/app/id{track_id}"


async def create_on_demand_job(
    session: AsyncSession,
    *,
    user_id: int,
    raw_keyword: str,
    config: OnDemandConfig | None = None,
) -> OnDemandJobRow:
    """校验配额并创建 queued 任务；调用方负责调度执行。"""
    cfg = config or get_on_demand_config()
    if not cfg.enabled:
        raise OnDemandDisabledError()
    await _recover_stale_jobs(session, cfg)
    try:
        keyword, normalized = validate_live_query(raw_keyword, get_live_probe_config())
    except LiveProbeInputError as exc:
        raise OnDemandError(str(exc)) from exc

    await session.execute(select(AppUser.id).where(AppUser.id == user_id).with_for_update())
    active = int(
        (
            await session.execute(
                select(func.count(OnDemandJob.id)).where(
                    OnDemandJob.user_id == user_id,
                    OnDemandJob.status.in_(("queued", "running")),
                    OnDemandJob.expires_at > datetime.now(UTC),
                )
            )
        ).scalar_one()
    )
    if active >= cfg.max_active_jobs_per_user:
        raise OnDemandLimitError("你已有补采任务在运行，请等它完成")
    daily = int(
        (
            await session.execute(
                select(func.count(OnDemandJob.id)).where(
                    OnDemandJob.user_id == user_id,
                    OnDemandJob.created_at >= _day_start(),
                )
            )
        ).scalar_one()
    )
    if daily >= cfg.daily_jobs_per_user:
        raise OnDemandLimitError("本日补采次数已达上限，请明天再试")
    global_active = int(
        (
            await session.execute(
                select(func.count(OnDemandJob.id)).where(
                    OnDemandJob.status.in_(("queued", "running")),
                    OnDemandJob.expires_at > datetime.now(UTC),
                )
            )
        ).scalar_one()
    )
    if global_active >= cfg.max_global_jobs:
        raise OnDemandLimitError("补采任务排队已满，请稍后再试")

    job = OnDemandJob(
        user_id=user_id,
        keyword=keyword,
        normalized_keyword=normalized,
        status="queued",
        expires_at=datetime.now(UTC) + timedelta(days=cfg.job_ttl_days),
    )
    session.add(job)
    await session.commit()
    return await get_on_demand_job(session, user_id=user_id, job_id=int(job.id))


async def _recover_stale_jobs(session: AsyncSession, cfg: OnDemandConfig) -> None:
    """queued/running 超时或已过期 → failed，并同步关闭对应 TaskRun。

    创建/列表/详情入口都调用，避免 API 重启后僵尸任务长期占用个人与全局配额。
    """
    now = datetime.now(UTC)
    cutoff = now - timedelta(minutes=cfg.stale_minutes)
    stale = (
        (
            await session.execute(
                select(OnDemandJob).where(
                    OnDemandJob.status.in_(("queued", "running")),
                    or_(
                        OnDemandJob.expires_at <= now,
                        and_(OnDemandJob.status == "queued", OnDemandJob.created_at < cutoff),
                        and_(
                            OnDemandJob.status == "running",
                            OnDemandJob.started_at < cutoff,
                        ),
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    if not stale:
        return
    for job in stale:
        job.status = "failed"
        job.finished_at = now
        job.error_message = "stale_or_expired"
        await session.execute(
            update(TaskRun)
            .where(
                TaskRun.task_name == TASK_ON_DEMAND,
                TaskRun.trace_id == f"ondemand:{int(job.id)}",
                TaskRun.status == "running",
            )
            .values(status="failed", finished_at=now, error_message="stale_or_expired")
        )
    await session.commit()


async def get_on_demand_job(
    session: AsyncSession, *, user_id: int, job_id: int, config: OnDemandConfig | None = None
) -> OnDemandJobRow:
    """取本人未过期任务；过期/非本人 404。"""
    cfg = config or get_on_demand_config()
    await _recover_stale_jobs(session, cfg)
    job = (
        await session.execute(
            select(OnDemandJob).where(
                OnDemandJob.id == job_id,
                OnDemandJob.user_id == user_id,
                OnDemandJob.expires_at > datetime.now(UTC),
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise OnDemandNotFoundError()
    items = (
        (
            await session.execute(
                select(OnDemandItem)
                .where(OnDemandItem.job_id == job_id)
                .order_by(OnDemandItem.review_date.desc(), OnDemandItem.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return _to_row(job, items)


async def list_on_demand_jobs(
    session: AsyncSession, *, user_id: int, limit: int = 10
) -> list[OnDemandJobRow]:
    """本人最近任务；不含已过期任务。"""
    await _recover_stale_jobs(session, get_on_demand_config())
    jobs = (
        (
            await session.execute(
                select(OnDemandJob)
                .where(
                    OnDemandJob.user_id == user_id,
                    OnDemandJob.expires_at > datetime.now(UTC),
                )
                .order_by(OnDemandJob.created_at.desc(), OnDemandJob.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    rows: list[OnDemandJobRow] = []
    for job in jobs:
        items = (
            (
                await session.execute(
                    select(OnDemandItem)
                    .where(OnDemandItem.job_id == job.id)
                    .order_by(OnDemandItem.review_date.desc(), OnDemandItem.id.desc())
                )
            )
            .scalars()
            .all()
        )
        rows.append(_to_row(job, items))
    return rows


def _to_row(job: OnDemandJob, items: Sequence[OnDemandItem]) -> OnDemandJobRow:
    return OnDemandJobRow(
        id=int(job.id),
        keyword=str(job.keyword),
        status=str(job.status),
        item_count=int(job.item_count),
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        expires_at=job.expires_at,
        items=[
            OnDemandItemRow(
                id=int(item.id),
                track_id=int(item.track_id),
                product_name=str(item.product_name),
                source_url=str(item.source_url),
                rating=item.rating,
                review_date=item.review_date,
                summary_60=str(item.summary_60),
            )
            for item in items
        ],
    )


def schedule_on_demand_job(job_id: int) -> None:
    """API 进程内调度；重启中断由 stale 恢复（TD）。"""
    task = asyncio.create_task(run_on_demand_job(job_id))
    _LOCAL_TASKS.add(task)
    task.add_done_callback(_LOCAL_TASKS.discard)


async def run_on_demand_job(
    job_id: int,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    search_func: Callable[..., Any] | None = None,
    source_factory: Callable[[Any], Any] | None = None,
) -> None:
    """执行 queued 任务；失败只写 job/task_run，不向请求抛错。"""
    factory = session_factory or get_session_factory()
    cfg = get_on_demand_config()
    async with factory() as session:
        job = (
            await session.execute(
                select(OnDemandJob).where(OnDemandJob.id == job_id).with_for_update()
            )
        ).scalar_one_or_none()
        if job is None or job.status != "queued":
            return
        if not cfg.enabled:
            job.status = "failed"
            job.finished_at = datetime.now(UTC)
            job.error_message = "on_demand_disabled"
            await session.commit()
            return
        job.status = "running"
        job.started_at = datetime.now(UTC)
        await session.commit()
        run = TaskRun(
            task_name=TASK_ON_DEMAND,
            source=ON_DEMAND_SOURCE,
            status="running",
            trace_id=f"ondemand:{job_id}",
        )
        session.add(run)
        await session.commit()
        run_id = int(run.id)

        items_added = 0
        failures = 0
        empty_feeds = 0
        apps: list[dict[str, Any]] = []
        search_fn = search_func or search_apps
        make_source = source_factory or AppStoreReviewSource
        try:
            settings = get_collector_config().appstore
            if not settings.search_url:
                raise FetchError("appstore.search_url 未配置")
            settings = settings.model_copy(update={"max_retries": cfg.max_retries})
            async with httpx.AsyncClient(timeout=cfg.request_timeout_seconds) as client:
                apps = await search_fn(client, str(job.keyword), settings, limit=cfg.max_apps)
                seen: set[str] = set()
                for app in apps[: cfg.max_apps]:
                    if items_added >= cfg.max_reviews:
                        break
                    track_id = int(app["track_id"])
                    try:
                        page = await make_source(settings).fetch_track_page(client, track_id, 1)
                    except FetchError as exc:
                        if "empty review feed" in str(exc):
                            empty_feeds += 1
                        else:
                            failures += 1
                        continue
                    except (KeyError, TypeError):
                        failures += 1
                        continue
                    for raw in page.items:
                        if items_added >= cfg.max_reviews:
                            break
                        if raw.source_ref in seen:
                            continue
                        content = _label(raw.payload, "content")
                        if content is None:
                            continue
                        summary = _normalize_summary(content, cfg.summary_max_chars)
                        if not summary:
                            continue
                        seen.add(raw.source_ref)
                        session.add(
                            OnDemandItem(
                                job_id=job_id,
                                track_id=track_id,
                                product_name=str(app["name"]),
                                source_url=_safe_view_url(app, settings.country, track_id),
                                rating=_rating(raw.payload),
                                review_date=raw.review_date,
                                summary_60=summary,
                                source_ref=raw.source_ref,
                            )
                        )
                        items_added += 1
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - 后台任务失败要留痕
            await session.rollback()
            failed_job = await session.get(OnDemandJob, job_id)
            if failed_job is not None:
                failed_job.status = "failed"
                failed_job.finished_at = datetime.now(UTC)
                failed_job.error_message = f"{type(exc).__name__}: {str(exc)[:300]}"
            failed_run = await session.get(TaskRun, run_id)
            if failed_run is not None:
                failed_run.status = "failed"
                failed_run.finished_at = datetime.now(UTC)
                failed_run.added_count = items_added
                failed_run.error_message = f"{type(exc).__name__}: {str(exc)[:300]}"
            await session.commit()
            return

        if failures == 0:
            status = "success"
        elif items_added:
            status = "partial"
        else:
            status = "failed"
        detail = json.dumps(
            {
                "apps": len(apps),
                "items": items_added,
                "failed_apps": failures,
                "empty_feeds": empty_feeds,
            },
            ensure_ascii=False,
        )
        job = await session.get(OnDemandJob, job_id)
        if job is not None:
            job.status = status
            job.item_count = items_added
            job.finished_at = datetime.now(UTC)
            job.error_message = detail if failures or empty_feeds else None
        finished_run = await session.get(TaskRun, run_id)
        if finished_run is not None:
            finished_run.status = status
            finished_run.finished_at = datetime.now(UTC)
            finished_run.added_count = items_added
            finished_run.error_message = detail if failures or empty_feeds else None
        await session.commit()
