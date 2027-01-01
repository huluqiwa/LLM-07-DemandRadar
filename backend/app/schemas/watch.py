"""DR-049 监控词接口结构。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class WatchKeywordCreateRequest(BaseModel):
    """添加监控词。"""

    keyword: str = Field(min_length=1, max_length=100)


class WatchHitItem(BaseModel):
    """一条监控词命中。"""

    id: int
    source: str
    term: str
    last_seen: date
    seen_count: int
    position: int | None = None


class WatchKeywordItem(BaseModel):
    """一个监控词。"""

    id: int
    keyword: str
    status: Literal["active", "disabled"]
    last_checked_at: datetime | None = None
    last_hit_at: datetime | None = None
    hit_count: int
    last_error: str | None = None
    created_at: datetime
    hits: list[WatchHitItem] = Field(default_factory=list)


class WatchKeywordListResponse(BaseModel):
    """本人监控词列表。"""

    items: list[WatchKeywordItem]
    total: int
    max_keywords: int
    keyword_max_chars: int


class AdminWatchKeywordListResponse(BaseModel):
    """后台监控词列表。"""

    items: list[WatchKeywordItem]
    total: int


class AdminWatchStatusRequest(BaseModel):
    """后台启用/禁用监控词。"""

    status: Literal["active", "disabled"]
