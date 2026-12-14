"""常驻进程的公共运行时：心跳文件 + 优雅退出。

worker 与 scheduler 在 DR-001 阶段都只是空壳，但必须满足三件事：
1. 能被 container healthcheck 判断活死（心跳文件 mtime，比 ping 端口更真实）；
2. 收到 SIGTERM 后优雅退出，不留下半截任务；
3. 日志行是 JSON，便于后续采集入库。
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from pathlib import Path

logger = logging.getLogger("demand_radar.runtime")

#: 心跳文件的最大允许陈旧秒数，container healthcheck 用同一数值判断。
HEARTBEAT_MAX_AGE_SECONDS = 90


def heartbeat_path(name: str) -> Path:
    """心跳文件路径。容器内为 /tmp/<name>.heartbeat。"""
    return Path(os.environ.get("HEARTBEAT_DIR", "/tmp")) / f"{name}.heartbeat"


def touch_heartbeat(name: str) -> None:
    """刷新心跳。写失败不应让进程崩掉，只记日志。"""
    try:
        heartbeat_path(name).write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        logger.warning("heartbeat write failed for %s", name)


def heartbeat_is_fresh(name: str) -> bool:
    """心跳是否新鲜。健康检查脚本也调用这个函数，保证判断口径唯一。"""
    path = heartbeat_path(name)
    if not path.exists():
        return False
    return (time.time() - path.stat().st_mtime) < HEARTBEAT_MAX_AGE_SECONDS


async def run_forever(name: str, tick_seconds: int = 5) -> None:
    """空壳主循环：刷心跳、等退出信号。业务逻辑在后续功能点接入。"""
    stop = asyncio.Event()

    def _on_signal() -> None:
        logger.info("%s received stop signal", name)
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _on_signal)
        except NotImplementedError:  # pragma: no cover - Windows 本地调试
            signal.signal(sig, lambda *_: _on_signal())

    logger.info("%s started, tick=%ss", name, tick_seconds)
    while not stop.is_set():
        touch_heartbeat(name)
        try:
            await asyncio.wait_for(stop.wait(), timeout=tick_seconds)
        except TimeoutError:
            continue
    logger.info("%s stopped cleanly", name)
