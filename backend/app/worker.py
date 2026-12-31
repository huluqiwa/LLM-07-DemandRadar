"""worker 进程：领取 daily_collect 父任务并执行八步（DR-046）。

worker 保留心跳与优雅退出；长流水线执行期间心跳由独立协程刷新。
"""

from __future__ import annotations

import asyncio
import logging
import signal
from datetime import datetime

from app.collector.config import get_collector_config
from app.config import get_settings
from app.daily_config import get_daily_config
from app.db import get_session_factory
from app.runtime import HEARTBEAT_MAX_AGE_SECONDS, heartbeat_path
from app.services.daily_pipeline import (
    DailyClaim,
    claim_daily_job,
    execute_daily_pipeline,
    fail_daily_job,
)

logger = logging.getLogger("demand_radar.worker")


async def _heartbeat_loop(stop: asyncio.Event) -> None:
    """每 1/3 心跳有效期刷新一次 worker 心跳文件，直到 stop 置位。"""
    path = heartbeat_path("worker")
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


async def execute_claimed_job(claim: DailyClaim) -> None:
    """在独立 session 中执行已领取父任务；异常兜底标父任务 failed。"""
    async with get_session_factory()() as session:
        try:
            summary = await execute_daily_pipeline(session, claim.parent_id, claim=claim)
            logger.info(
                "daily_collect finished parent=%s status=%s steps=%d",
                summary.parent_id,
                summary.status,
                len(summary.steps),
            )
        except Exception as exc:  # noqa: BLE001 - 父任务失败必须留痕，不裸崩 worker
            logger.warning(
                "daily_collect execution failed parent=%s err=%s",
                claim.parent_id,
                type(exc).__name__,
            )
            await fail_daily_job(
                session,
                claim.parent_id,
                f"worker_error: {type(exc).__name__}: {str(exc)[:200]}",
                owner=claim.owner,
            )


async def run_worker_loop() -> None:
    """常驻 worker：心跳 + 轮询 daily_collect 父任务。"""
    cfg = get_daily_config()
    stop = asyncio.Event()
    try:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # pragma: no cover - Windows
                signal.signal(sig, lambda *_: stop.set())
    except Exception:  # noqa: BLE001
        logger.warning("worker signal registration failed")

    heartbeat = asyncio.create_task(_heartbeat_loop(stop))
    logger.info("worker started poll=%ss", cfg.worker_poll_seconds)
    try:
        while not stop.is_set():
            try:
                async with get_session_factory()() as session:
                    claim = await claim_daily_job(session, lease_seconds=cfg.claim_lease_seconds)
                if claim is not None:
                    await execute_claimed_job(claim)
                    continue
            except Exception as exc:  # noqa: BLE001 - 轮询失败不退出
                logger.warning("worker poll failed err=%s", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=cfg.worker_poll_seconds)
            except TimeoutError:
                continue
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        logger.info("worker stopped cleanly")


def main() -> None:
    """启动 worker 常驻循环（启动即校验 daily/collector 配置）。"""
    settings = get_settings()
    get_daily_config()
    collector = get_collector_config()
    if collector.suggest is None:
        raise RuntimeError("config/collector.yaml 缺少 suggest 段")
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    asyncio.run(run_worker_loop())


if __name__ == "__main__":
    main()
