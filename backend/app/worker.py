"""worker 入口。DR-001 阶段为空壳，只负责存活与优雅退出。

真正的采集与流水线在 DR-012 / DR-013 / DR-021~023 接入，接入方式是给 `run_forever` 传入任务函数，
不在这里堆业务代码。
"""

from __future__ import annotations

import asyncio
import logging

from app.config import get_settings
from app.runtime import run_forever


def main() -> None:
    """启动 worker 常驻循环。"""
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    asyncio.run(run_forever("worker"))


if __name__ == "__main__":
    main()
