"""DR-051 异步补采接口结构。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class OnDemandCreateRequest(BaseModel):
    """创建按词补采任务。"""

    keyword: str = Field(min_length=1, max_length=100)


class OnDemandItem(BaseModel):
    """一条临时评论摘要。"""

    id: int
    track_id: int
    product_name: str
    source_url: str
    rating: int | None = None
    review_date: date
    summary_60: str


class OnDemandJob(BaseModel):
    """一个补采任务。"""

    id: int
    keyword: str
    status: Literal["queued", "running", "success", "partial", "failed"]
    item_count: int
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime
    poll_seconds: int = 2
    items: list[OnDemandItem] = Field(default_factory=list)


class OnDemandJobListResponse(BaseModel):
    """本人最近补采任务。"""

    items: list[OnDemandJob]
    total: int
