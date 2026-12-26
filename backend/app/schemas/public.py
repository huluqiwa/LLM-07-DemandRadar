"""公开前台接口的数据结构（design §5.1）。

只暴露结构化字段：不包含评论正文、联系信息、后台草稿状态；所有日期以 ISO 字符串输出。
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ClusterListItem(BaseModel):
    """首页需求卡所需的单个已发布簇字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    one_liner: str | None = None
    theme_code: str | None = None
    theme_name: str | None = None
    category_code: str | None = None
    category_name: str | None = None
    gap_score: float | None = None
    trend: Literal["up", "down", "flat"] | None = None
    signal_level: Literal["A", "B", "C"] | None = None
    evidence_count: int = 0
    product_count: int = 0
    coverage_start: date | None = None
    coverage_end: date | None = None


class ClusterListResponse(BaseModel):
    """`GET /api/clusters` 响应：列表 + 分页 + 数据截止日。"""

    items: list[ClusterListItem]
    page: int
    size: int
    total: int
    total_pages: int
    sort: Literal["gap"]
    data_cutoff: date | None = None


class MetaResponse(BaseModel):
    """`GET /api/meta` 最小响应：数据截止日与已发布簇数。"""

    data_cutoff: date | None = None
    published_cluster_count: int


class ErrorResponse(BaseModel):
    """统一错误响应契约（design §5.1）。"""

    code: str
    message: str
    trace_id: str
