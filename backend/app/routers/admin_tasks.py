"""DR-045 后台任务监控与手动补跑路由（受 `/api/admin/*` 中间件保护）。"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_event
from app.auth_config import get_auth_config
from app.db import get_session
from app.deps.auth import require_admin_actor
from app.errors import error_response, get_trace_id
from app.schemas.tasks_admin import TaskMonitorResponse, TaskRerunRequest, TaskRerunResponse
from app.services import backfill as backfill_service
from app.services import task_monitor as monitor_service
from app.services.backfill import BackfillError

router = APIRouter(prefix="/admin/tasks", tags=["admin-tasks"])

_background_tasks: set[asyncio.Task[None]] = set()


def _error(request: Request, exc: BackfillError) -> Any:
    return error_response(request, exc.status_code, exc.code, exc.message)


@router.get("", response_model=TaskMonitorResponse)
async def list_tasks(
    session: Annotated[AsyncSession, Depends(get_session)],
    _actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """任务监控总览：每个配置任务项的最近运行/耗时/新增/状态/失败原因/告警。"""
    return await monitor_service.list_task_monitor(session)


@router.post("/{source}/rerun", status_code=202, response_model=TaskRerunResponse)
async def rerun_task(
    request: Request,
    source: str,
    payload: TaskRerunRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    actor: Annotated[int, Depends(require_admin_actor)],
) -> Any:
    """手动补跑指定日期（当前仅 appstore_review）；先落 running 任务再后台执行。"""
    try:
        target_date = backfill_service.parse_backfill_date(payload.date)
        run_id = await backfill_service.start_backfill(
            session, source=source, target_date=target_date
        )
    except BackfillError as exc:
        return _error(request, exc)
    write_audit_event(
        "task_rerun_requested",
        result="success",
        user_id=actor,
        role="admin",
        method="POST",
        path=f"/api/admin/tasks/{source}/rerun",
        reason=f"task_run_id={run_id};source={source};date={target_date.isoformat()}",
        trace_id=get_trace_id(request),
        config=get_auth_config(),
    )

    async def _runner() -> None:
        await backfill_service.run_backfill_job(run_id, target_date)

    task = asyncio.create_task(_runner())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return TaskRerunResponse(
        task_run_id=run_id,
        source=source,
        date=target_date,
        status="running",
    )
