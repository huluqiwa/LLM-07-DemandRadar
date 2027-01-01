"""scheduler 进程：业务时区到点创建 daily_collect 父任务，不执行长流水线（DR-046）。

轻量容器只做时间判定与入队；worker 负责执行八步。scheduler 重启后按业务日
查询父任务是否存在，存在即不再自动触发（GWT-4）。
"""

from __future__ import annotations

import asyncio
import logging
import signal
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.collector.config import get_collector_config
from app.config import get_settings
from app.daily_config import DailyConfig, get_daily_config
from app.db import get_session_factory
from app.runtime import HEARTBEAT_MAX_AGE_SECONDS, heartbeat_path
from app.services.daily_pipeline import (
    DAILY_SOURCE_SCHEDULER,
    ensure_daily_job,
    get_daily_job,
)

logger = logging.getLogger("demand_radar.scheduler")


def _parse_run_time(value: str) -> tuple[int, int]:
    """把 HH:MM 配置解析为 (hour, minute)。"""
    hour, minute = value.split(":", 1)
    return int(hour), int(minute)


async def ensure_due_daily_job(
    business_now: datetime | None = None,
    *,
    config: DailyConfig | None = None,
) -> int | None:
    """到点且当天无父任务时创建父任务；返回新建父任务 id（已有/未到点返回 None）。"""
    cfg = config or get_daily_config()
    if not cfg.enabled:
        return None
    settings = get_settings()
    now = business_now or datetime.now(ZoneInfo(settings.tz))
    run_hour, run_minute = _parse_run_time(cfg.run_time)
    if (now.hour, now.minute) < (run_hour, run_minute):
        return None
    business_date: date = now.date()
    async with get_session_factory()() as session:
        existing = await get_daily_job(session, business_date)
        if existing is not None:
            return None
        run, created = await ensure_daily_job(
            session,
            business_date,
            source=DAILY_SOURCE_SCHEDULER,
            trigger="scheduler",
        )
        if not created:
            return None
        logger.info("daily_collect enqueued date=%s task_run_id=%s", business_date, run.id)
        return int(run.id)


async def _heartbeat_loop(stop: asyncio.Event) -> None:
    """每 1/3 心跳有效期刷新一次 scheduler 心跳文件，直到 stop 置位。"""
    path = heartbeat_path("scheduler")
    while not stop.is_set():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(int(datetime.now().timestamp())), encoding="utf-8")
        except OSError:
            logger.warning("heartbeat write failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(1, HEARTBEAT_MAX_AGE_SECONDS // 3))
        except TimeoutError:
            continue


async def run_scheduler_loop() -> None:
    """常驻调度循环：刷心跳 + 每 tick 检查一次到点入队。"""
    cfg = get_daily_config()
    stop = asyncio.Event()
    try:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # pragma: no cover - Windows
                signal.signal(sig, lambda *_: stop.set())
    except Exception:  # noqa: BLE001 - 信号登记异常不阻止主循环
        logger.warning("scheduler signal registration failed")

    heartbeat = asyncio.create_task(_heartbeat_loop(stop))
    logger.info("scheduler started run_time=%s tick=%ss", cfg.run_time, cfg.scheduler_tick_seconds)
    try:
        while not stop.is_set():
            try:
                await ensure_due_daily_job(config=cfg)
            except Exception as exc:  # noqa: BLE001 - 单次 tick 失败不让调度器退出
                logger.warning("scheduler tick failed err=%s", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=cfg.scheduler_tick_seconds)
            except TimeoutError:
                continue
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        logger.info("scheduler stopped cleanly")


def main() -> None:
    """启动 scheduler 常驻循环（启动即校验 daily/collector 配置）。"""
    settings = get_settings()
    get_daily_config()
    collector = get_collector_config()
    if collector.suggest is None:
        raise RuntimeError("config/collector.yaml 缺少 suggest 段")
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    asyncio.run(run_scheduler_loop())


if __name__ == "__main__":
    main()
