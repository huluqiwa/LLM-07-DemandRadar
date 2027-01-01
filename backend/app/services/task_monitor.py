"""DR-045 任务监控服务：按配置聚合 task_run/task_state，计算耗时与连续失败告警。"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tasks import TaskRun, TaskState
from app.schemas.tasks_admin import (
    TaskLastRun,
    TaskMonitorItem,
    TaskMonitorResponse,
    TaskRecentRun,
)
from app.services.backfill import recover_stale_backfill_runs
from app.services.notifications import dispatch_task_alert
from app.tasks_config import TasksConfig, get_tasks_config

_ERROR_MAX_CHARS = 500
_STREAK_LOOKBACK_LIMIT = 50

#: 进程内告警去重：同一任务项同一最近失败运行（failed/degraded）id 只写一次 warning。
_ALERT_LOGGED: dict[tuple[str, str], int | None] = {}


def duration_ms(started_at: datetime, finished_at: datetime | None) -> int | None:
    """计算任务耗时（毫秒）；未结束返回 None，负数归零。"""
    if finished_at is None:
        return None
    delta = (finished_at - started_at).total_seconds() * 1000
    return max(0, int(delta))


def truncate_error(message: str | None) -> str | None:
    """失败原因截断到 500 字以内，空串按 None 处理。"""
    if not message:
        return None
    text = str(message)
    return text if len(text) <= _ERROR_MAX_CHARS else text[:_ERROR_MAX_CHARS]


def daily_run_error(run: TaskRun) -> str | None:
    """把 daily_collect 父 JSON 压成可读错误；成功/进行中不展示历史错误，partial 展示降级步骤。"""
    if run.status in ("success", "running"):
        return None
    if not run.error_message:
        return None
    try:
        payload = json.loads(run.error_message)
    except (ValueError, TypeError):
        return truncate_error(run.error_message)
    if not isinstance(payload, dict):
        return truncate_error(run.error_message)
    fatal = payload.get("fatal_error")
    if isinstance(fatal, str) and fatal:
        return truncate_error(fatal)
    steps = payload.get("steps")
    if isinstance(steps, list):
        degraded: str | None = None
        for step in steps:
            if not isinstance(step, dict):
                continue
            name = str(step.get("name") or "unknown")
            status = str(step.get("status") or "")
            reason = str(step.get("error") or "")
            if status == "failed":
                return truncate_error(f"步骤 {name} 失败: {reason or 'unknown'}")
            if status == "degraded" and degraded is None:
                degraded = f"步骤 {name} 降级: {reason or '降级继续'}"
        if degraded is not None:
            return truncate_error(degraded)
        return None
    return truncate_error(run.error_message)


def _last_run_view(run: TaskRun) -> TaskLastRun:
    error = (
        daily_run_error(run)
        if run.task_name == "daily_collect"
        else truncate_error(run.error_message)
    )
    return TaskLastRun(
        id=int(run.id),
        task_name=run.task_name,
        env=run.env,
        target_date=run.target_date,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_ms=duration_ms(run.started_at, run.finished_at),
        added_count=int(run.added_count or 0),
        failed_pages=list(run.failed_pages or []),
        error_message=error,
    )


def compute_fail_streak(statuses: list[str]) -> int:
    """从新到旧计算连续失败次数：failed/degraded 计数，partial 中性，success 清零。"""
    streak = 0
    for status in statuses:
        if status in ("failed", "degraded"):
            streak += 1
        elif status == "success":
            break
        # partial / running 视为中性，继续往更早记录看
    return streak


async def _source_state_map(session: AsyncSession) -> dict[str, TaskState]:
    rows = (await session.execute(select(TaskState))).scalars().all()
    return {str(row.source): row for row in rows}


async def list_task_monitor(
    session: AsyncSession, *, config: TasksConfig | None = None
) -> TaskMonitorResponse:
    """聚合受监控任务项的最近运行、连续失败次数与告警标记。"""
    cfg = config or get_tasks_config()
    await recover_stale_backfill_runs(session, config=cfg)
    states = await _source_state_map(session)
    items: list[TaskMonitorItem] = []
    for task in cfg.monitor_tasks:
        source_filter = [] if not task.match_source else [TaskRun.source == task.source]
        latest = (
            await session.execute(
                select(TaskRun)
                .where(TaskRun.task_name == task.task_name, *source_filter)
                .order_by(TaskRun.started_at.desc(), TaskRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        streak_rows = (
            await session.execute(
                select(TaskRun.id, TaskRun.status)
                .where(
                    TaskRun.task_name == task.task_name,
                    TaskRun.env == "live",
                    *source_filter,
                )
                .order_by(TaskRun.started_at.desc(), TaskRun.id.desc())
                .limit(_STREAK_LOOKBACK_LIMIT)
            )
        ).all()
        fail_streak = 0
        latest_failure_id: int | None = None
        for row_id, status in streak_rows:
            if status in ("failed", "degraded"):
                if latest_failure_id is None:
                    latest_failure_id = int(row_id)
                fail_streak += 1
            elif status == "success":
                break
        alert = fail_streak >= cfg.alert_fail_streak
        alert_key = (task.source, task.task_name)
        if alert:
            if _ALERT_LOGGED.get(alert_key) != latest_failure_id:
                dispatch_task_alert(
                    source=task.source,
                    task_name=task.task_name,
                    fail_streak=fail_streak,
                    last_run_id=latest_failure_id,
                )
                _ALERT_LOGGED[alert_key] = latest_failure_id
        else:
            _ALERT_LOGGED.pop(alert_key, None)
        state = states.get(task.source)
        items.append(
            TaskMonitorItem(
                key=task.key,
                source=task.source,
                task_name=task.task_name,
                label=task.label,
                kind=task.kind,
                rerun_enabled=task.rerun_enabled,
                last_run=_last_run_view(latest) if latest is not None else None,
                fail_streak=fail_streak,
                alert=alert,
                last_success_at=state.last_success_at if state is not None else None,
                coverage_start=state.coverage_start if state is not None else None,
                coverage_end=state.coverage_end if state is not None else None,
            )
        )

    recent_rows = (
        (
            await session.execute(
                select(TaskRun)
                .order_by(TaskRun.started_at.desc(), TaskRun.id.desc())
                .limit(cfg.recent_runs_limit)
            )
        )
        .scalars()
        .all()
    )
    recent_runs = [
        TaskRecentRun(
            source=row.source,
            **_last_run_view(row).model_dump(),
        )
        for row in recent_rows
    ]
    return TaskMonitorResponse(
        items=items,
        recent_runs=recent_runs,
        generated_at=datetime.now(UTC),
    )
