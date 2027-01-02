"""DR-054 证据包导出/分享接口结构。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.opportunity import OpportunityBriefResponse

ExportFormat = Literal["markdown", "json", "pdf"]


class PublicExportConfig(BaseModel):
    """前端可见的有效导出/分享配置（不含内部路径/密钥）。"""

    enabled: bool
    share_ttl_days: int
    share_min_ttl_days: int
    share_max_ttl_days: int
    share_option_days: list[int] = Field(default_factory=list)


class OpportunityExportRequest(BaseModel):
    """导出请求：格式白名单。"""

    format: ExportFormat


class OpportunityExportResponse(BaseModel):
    """导出结果：Markdown/JSON 返回正文；PDF 返回空正文并引导打印页。"""

    cluster_id: int
    format: ExportFormat
    filename: str
    content_type: str
    content: str
    exported_at: datetime


class ShareCreateRequest(BaseModel):
    """创建分享链接请求；expires_days 缺省用配置默认值。"""

    expires_days: int | None = Field(default=None, ge=1, le=365)


class ShareCreateResponse(BaseModel):
    """创建分享结果；token 只在创建时返回一次。"""

    id: int
    cluster_id: int
    token: str
    path: str
    expires_at: datetime


class ShareItem(BaseModel):
    """分享列表项：不返回 token / token_hash。"""

    id: int
    cluster_id: int
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
    active: bool
    cluster_visible: bool = True


class ShareListResponse(BaseModel):
    """当前用户对某簇的分享列表。"""

    items: list[ShareItem] = Field(default_factory=list)


class SharedOpportunityResponse(BaseModel):
    """公开只读分享页响应：包装机会简报与分享元数据。"""

    shared: bool = True
    expires_at: datetime
    brief: OpportunityBriefResponse
