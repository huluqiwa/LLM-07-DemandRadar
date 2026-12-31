"""DR-045 后台任务监控与更新日志接口数据结构。"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class TaskLastRun(BaseModel):
    """最近一次任务运行摘要。"""

    id: int
    task_name: str
    env: str
    target_date: date | None
    status: str
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    added_count: int
    failed_pages: list[int]
    error_message: str | None


class TaskMonitorItem(BaseModel):
    """一个受监控任务项的状态。"""

    key: str
    source: str
    task_name: str
    label: str
    kind: str
    rerun_enabled: bool
    last_run: TaskLastRun | None
    fail_streak: int
    alert: bool
    last_success_at: datetime | None
    coverage_start: date | None
    coverage_end: date | None


class TaskRecentRun(TaskLastRun):
    """最近运行历史行（带 source）。"""

    source: str | None


class TaskMonitorResponse(BaseModel):
    """任务监控总览。"""

    items: list[TaskMonitorItem]
    recent_runs: list[TaskRecentRun]
    generated_at: datetime


class TaskRerunRequest(BaseModel):
    """手动补跑请求体。"""

    model_config = ConfigDict(extra="ignore")

    date: str = Field(min_length=10, max_length=10)


class TaskRerunResponse(BaseModel):
    """手动补跑受理响应（202）。"""

    task_run_id: int
    source: str
    date: date
    status: str


class UpdateLogItem(BaseModel):
    """每日更新日志行。"""

    id: int
    log_date: date
    data_cutoff: date | None
    source_added: dict[str, int]
    new_clusters: int
    published_clusters: int
    generated_at: datetime


class UpdateLogListResponse(BaseModel):
    """后台更新日志列表。"""

    items: list[UpdateLogItem]
    total: int


class UpdateLogGenerateRequest(BaseModel):
    """后台生成更新日志请求体（date 可空，默认今天）。"""

    model_config = ConfigDict(extra="ignore")

    date: str | None = Field(default=None, min_length=10, max_length=10)


class UpdateLogLatestResponse(BaseModel):
    """公开最新更新日志响应。"""

    item: UpdateLogItem | None
