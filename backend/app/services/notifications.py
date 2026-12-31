"""DR-045 告警外发预留接口（D12）。

B3 口径：告警通道做成用户自定义接入的产品能力，具体通道清单另行设计确认。
本点只建 `notification_channel` 空表并预留 `dispatch_task_alert` 接口；
当前实现只写结构化 warning 日志，不读取配置、不发任何网络请求。
"""

from __future__ import annotations

import logging

logger = logging.getLogger("demand_radar.notifications")


def dispatch_task_alert(
    *,
    source: str,
    task_name: str,
    fail_streak: int,
    last_run_id: int | None,
) -> None:
    """任务连续失败达到阈值时触发告警（一期仅结构化日志 + 看板标红）。

    参数:
        source: 任务源标识。
        task_name: 任务名。
        fail_streak: 连续失败次数。
        last_run_id: 最近一次失败 task_run id（可空）。
    """
    logger.warning(
        "task_source_alert source=%s task_name=%s fail_streak=%s last_run_id=%s",
        source,
        task_name,
        fail_streak,
        last_run_id,
    )
