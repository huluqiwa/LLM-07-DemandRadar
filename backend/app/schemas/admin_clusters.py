"""后台簇审核发布接口的数据结构（DR-043）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AdminClusterListItem(BaseModel):
    """后台簇列表行（只含审核所需字段，不含 evidence.body）。"""

    id: int
    title: str
    status: str
    version: int
    evidence_count: int
    product_count: int
    coverage_start: date | None
    coverage_end: date | None
    gap_score: float | None
    trend: str | None
    signal_level: str | None
    published_at: datetime | None
    published_by: int | None
    published_version: int | None
    gate_blockers: list[str]


class AdminClusterListResponse(BaseModel):
    """后台簇审核列表响应（状态筛选 + 分页）。"""

    items: list[AdminClusterListItem]
    page: int
    size: int
    total: int
    total_pages: int


class AdminClusterFields(BaseModel):
    """簇工作字段（后台详情/更新返回）。"""

    id: int
    title: str
    one_liner: str | None
    category_id: int | None
    category_name: str | None
    theme_id: int | None
    theme_name: str | None
    scene_tags: list[str]
    audience_tags: list[str]
    counter_evidence: str | None
    status: str
    version: int
    gap_score: float | None
    signal_level: str | None
    trend: str | None
    evidence_count: int
    product_count: int
    coverage_start: date | None
    coverage_end: date | None
    published_at: datetime | None
    published_by: int | None
    gate_blockers: list[str]


class AdminClusterMemberItem(BaseModel):
    """审核详情里的成员证据摘要（绝不返回正文 body）。"""

    evidence_id: int
    product_id: int
    product_name: str
    summary_60: str
    rating: int | None
    review_date: date
    theme_id: int | None


class AdminClusterVersionItem(BaseModel):
    """版本历史行。"""

    version: int
    published_at: datetime
    published_by: int | None


class AdminClusterLatestPublished(BaseModel):
    """最新已发布版本元信息。"""

    version: int
    published_at: datetime
    published_by: int | None
    published_by_email: str | None


class AdminClusterDetailResponse(BaseModel):
    """后台审核详情响应。"""

    cluster: AdminClusterFields
    latest_published: AdminClusterLatestPublished | None
    members: list[AdminClusterMemberItem]
    versions: list[AdminClusterVersionItem]


class AdminClusterUpdateRequest(BaseModel):
    """编辑簇工作字段的请求体；只处理显式出现的字段（如 one_liner:null 表示清空）。"""

    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, max_length=500)
    one_liner: str | None = Field(default=None, max_length=500)
    scene_tags: list[str] | None = None
    audience_tags: list[str] | None = None
    counter_evidence: str | None = Field(default=None, max_length=2000)


class AdminClusterPublishResponse(BaseModel):
    """发布/重新发布结果。"""

    cluster_id: int
    status: str
    version: int
    evidence_count: int
    product_count: int
    published_at: datetime
    republished: bool


class AdminClusterStateResponse(BaseModel):
    """下架/归档结果。"""

    cluster_id: int
    status: str
    version: int


class AdminClusterMergeRequest(BaseModel):
    """合并请求：把 source_id 合并进 target_id（路径里的 id 为 source）。"""

    model_config = ConfigDict(extra="ignore")

    target_id: int = Field(ge=1)


class AdminClusterMergeResponse(BaseModel):
    """合并结果。"""

    source_id: int
    target_id: int
    target_status: str
    target_version: int
    moved_evidence: int
    deduplicated_evidence: int


class AdminClusterSplitRequest(BaseModel):
    """拆分请求：从原簇拆出的非空真子集证据 ID。"""

    model_config = ConfigDict(extra="ignore")

    evidence_ids: list[int] = Field(min_length=1)


class AdminClusterSplitResponse(BaseModel):
    """拆分结果。"""

    cluster_id: int
    new_cluster_id: int
    cluster_status: str
    cluster_version: int
    new_cluster_version: int
    moved_evidence: int
    remaining_evidence: int


ClusterStatusFilter = Literal["draft", "published", "archived", "all"]
