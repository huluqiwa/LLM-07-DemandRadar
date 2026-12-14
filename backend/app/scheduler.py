"""scheduler 入口。DR-001 阶段为空壳，只负责存活与优雅退出。

每日 03:00 的 daily_collect 编排在 DR-046 接入，接入点是 `run_forever` 的 tick 回调，
不在本文件里写 cron 字面量。
"""

from __future__ import annotations

import asyncio
import logging

from app.config import get_settings
from app.runtime import run_forever


def main() -> None:
    """启动 scheduler 常驻循环。"""
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    asyncio.run(run_forever("scheduler", tick_seconds=10))


if __name__ == "__main__":
    main()
