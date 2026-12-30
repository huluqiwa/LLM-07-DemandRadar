"""收藏、反馈与用户删除接口的数据结构（DR-042）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.public import BIGINT_MAX


class FavoriteCreateRequest(BaseModel):
    """收藏请求体：只接收 cluster_id。"""

    model_config = ConfigDict(extra="ignore")

    cluster_id: int = Field(ge=1, le=BIGINT_MAX)


class FavoriteResponse(BaseModel):
    """收藏结果（新建与幂等重放返回同一结构）。"""

    cluster_id: int
    favorited: bool
    created_at: datetime


class FavoriteListResponse(BaseModel):
    """当前用户的收藏簇 ID 列表（仅已发布簇）。"""

    cluster_ids: list[int]


class FeedbackCreateRequest(BaseModel):
    """登录用户提交反馈的请求体。"""

    model_config = ConfigDict(extra="ignore")

    target_type: Literal["cluster", "product", "general"]
    target_id: int | None = Field(default=None, ge=1, le=BIGINT_MAX)
    content: str = Field(min_length=1, max_length=2000)


class FeedbackResponse(BaseModel):
    """反馈提交结果；重复提交同一幂等键返回同一 feedback_id。"""

    feedback_id: int
    status: str


class AdminFeedbackItem(BaseModel):
    """后台待处理反馈列表项（不含用户标识/邮箱/令牌）。"""

    id: int
    target_type: str
    target_id: int | None
    content: str
    status: str
    created_at: datetime


class AdminFeedbackListResponse(BaseModel):
    """后台待处理反馈列表（仅 pending）。"""

    items: list[AdminFeedbackItem]
    total: int


class AccountDeleteRequest(BaseModel):
    """删除用户请求体：必须输入当前密码确认。"""

    model_config = ConfigDict(extra="ignore")

    password: str = Field(min_length=1, max_length=512)
