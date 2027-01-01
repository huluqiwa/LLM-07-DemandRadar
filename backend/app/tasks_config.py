"""DR-045 任务监控配置：读取 `config/tasks.yaml` 并校验（缺失/非法不启动）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file

ALLOWED_RERUN_SOURCE = "appstore_review"


class MonitoredTask(BaseModel):
    """一个受监控任务项（source + task_name）。"""

    key: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=64)
    task_name: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)
    kind: Literal["collector", "pipeline", "manual"]
    # daily_collect 父任务可能由 scheduler 或 CLI 创建，允许监控项忽略 source。
    match_source: bool = True
    rerun_enabled: bool = False


class TasksConfig(BaseModel):
    """`config/tasks.yaml` 的强类型视图。"""

    alert_fail_streak: int = Field(ge=1, le=100)
    recent_runs_limit: int = Field(ge=1, le=200)
    update_log_history_limit: int = Field(ge=1, le=200)
    update_log_max_limit: int = Field(ge=1, le=500)
    backfill_stale_minutes: int = Field(ge=1, le=1440)
    monitor_tasks: list[MonitoredTask] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _validate(self) -> TasksConfig:
        if self.update_log_history_limit > self.update_log_max_limit:
            raise ValueError("update_log_history_limit 不能大于 update_log_max_limit")
        keys = [task.key for task in self.monitor_tasks]
        if len(set(keys)) != len(keys):
            raise ValueError("monitor_tasks.key 不能重复")
        pairs = [(task.source, task.task_name) for task in self.monitor_tasks]
        if len(set(pairs)) != len(pairs):
            raise ValueError("monitor_tasks 的 source + task_name 不能重复")
        for task in self.monitor_tasks:
            if task.rerun_enabled and task.source != ALLOWED_RERUN_SOURCE:
                raise ValueError("仅 appstore_review 采集任务允许 rerun_enabled")
            if task.rerun_enabled and task.kind != "collector":
                raise ValueError("仅 collector 任务允许 rerun_enabled")
        return self

    def task_by_key(self, key: str) -> MonitoredTask | None:
        """按 key 取受监控任务项。"""
        for task in self.monitor_tasks:
            if task.key == key:
                return task
        return None


def load_tasks_config(path: Path | None = None) -> TasksConfig:
    """读取并校验 `tasks.yaml`。"""
    cfg_path = path or find_config_file("tasks.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return TasksConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_tasks_config() -> TasksConfig:
    """进程级缓存读取任务监控配置（改文件后重启生效）。"""
    return load_tasks_config()
