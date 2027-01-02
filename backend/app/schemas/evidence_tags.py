"""DR-053 结构化需求标签后台接口结构。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class AdminEvidenceTagItem(BaseModel):
    """后台审核列表中的一条标签。"""

    id: int
    evidence_id: int
    tag_type: str
    tag_label: str
    value: str
    quote_60: str
    confidence: Literal["high", "medium", "low"]
    method: Literal["rule", "llm", "manual"]
    status: Literal["pending", "approved", "rejected"]
    product_name: str
    summary_60: str
    rating: int | None = None
    review_date: date
    created_at: datetime


class AdminEvidenceTagListResponse(BaseModel):
    """后台标签列表响应。"""

    items: list[AdminEvidenceTagItem] = Field(default_factory=list)
    total: int


class EvidenceTagReviewRequest(BaseModel):
    """批准/拒绝请求。"""

    status: Literal["approved", "rejected"]


class EvidenceTagReviewResponse(BaseModel):
    """审核结果。"""

    id: int
    status: Literal["approved", "rejected"]


class EvidenceTagMergeRequest(BaseModel):
    """同义标签合并请求。"""

    tag_type: str = Field(min_length=1, max_length=40)
    source_values: list[str] = Field(min_length=1, max_length=50)
    target_value: str = Field(min_length=1, max_length=120)


class EvidenceTagMergeResponse(BaseModel):
    """合并结果。"""

    updated: int
    deleted: int
