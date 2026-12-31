"""后台词表配置（主题词表 / 意图词表）接口数据结构（DR-044）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.public import BIGINT_MAX


class ThemeItem(BaseModel):
    """后台主题词表行。"""

    id: int
    code: str
    name: str
    parent_id: int | None
    keywords: list[str]
    regex_patterns: list[str]
    priority: int
    is_active: bool
    matched_evidence_count: int
    updated_at: datetime


class ThemeListResponse(BaseModel):
    """主题词表列表 + 未命中候选池总数。"""

    items: list[ThemeItem]
    pending_candidate_total: int


class ThemeCreateRequest(BaseModel):
    """新建主题请求体。"""

    model_config = ConfigDict(extra="ignore")

    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    parent_id: int | None = Field(default=None, ge=1, le=BIGINT_MAX)
    keywords: list[str] = Field(default_factory=list)
    regex_patterns: list[str] = Field(default_factory=list)
    priority: int = 0
    is_active: bool = True


class ThemeUpdateRequest(BaseModel):
    """编辑主题请求体（只处理显式字段；code 不可改）。"""

    model_config = ConfigDict(extra="ignore")

    code: str | None = None
    name: str | None = Field(default=None, max_length=200)
    parent_id: int | None = Field(default=None, ge=1, le=BIGINT_MAX)
    keywords: list[str] | None = None
    regex_patterns: list[str] | None = None
    priority: int | None = None
    is_active: bool | None = None


class ThemeDraft(BaseModel):
    """试跑用草稿主题规则（可含 id；新建主题无 id）。"""

    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    code: str = Field(min_length=1, max_length=80)
    name: str | None = Field(default=None, max_length=200)
    parent_id: int | None = None
    keywords: list[str] = Field(default_factory=list)
    regex_patterns: list[str] = Field(default_factory=list)
    priority: int = 0
    is_active: bool = True


class ThemeDryrunRequest(BaseModel):
    """主题词表试跑请求：提交完整草稿规则列表（不落库）。"""

    model_config = ConfigDict(extra="ignore")

    themes: list[ThemeDraft] = Field(min_length=1, max_length=300)


class ThemeDryrunSample(BaseModel):
    """试跑样例（仅 60 字摘要，绝不返回评论正文）。"""

    evidence_id: int
    product_id: int
    summary_60: str
    before_code: str | None
    after_code: str | None


class ThemeDryrunSide(BaseModel):
    """试跑一侧（改前/改后）的命中统计。"""

    matched: int
    unmatched: int
    by_theme: dict[str, int]


class ThemeDryrunBucket(BaseModel):
    """新增命中 / 失配命中 / 改判桶。"""

    count: int
    samples: list[ThemeDryrunSample]


class ThemeDryrunResponse(BaseModel):
    """主题试跑对比结果。"""

    sample_size: int
    before: ThemeDryrunSide
    after: ThemeDryrunSide
    newly_matched: ThemeDryrunBucket
    lost_matched: ThemeDryrunBucket
    changed_theme: ThemeDryrunBucket


class ThemeExportResponse(BaseModel):
    """当前 DB 主题词表导出。"""

    exported_at: datetime
    themes: list[ThemeItem]


class IntentTermItem(BaseModel):
    """后台意图词表行。"""

    id: int
    term: str
    term_type: Literal["evaluative", "category"]
    category_id: int | None
    category_name: str | None
    weight: float
    is_active: bool
    updated_at: datetime


class CategoryOption(BaseModel):
    """后台意图词表单的品类下拉选项。"""

    id: int
    code: str
    name: str


class IntentTermListResponse(BaseModel):
    """意图词表列表 + 启用品类选项。"""

    items: list[IntentTermItem]
    categories: list[CategoryOption]


class IntentTermCreateRequest(BaseModel):
    """新建意图词请求体。"""

    model_config = ConfigDict(extra="ignore")

    term: str = Field(min_length=1, max_length=200)
    term_type: Literal["evaluative", "category"]
    category_id: int | None = Field(default=None, ge=1, le=BIGINT_MAX)
    weight: float = 1.0
    is_active: bool = True


class IntentTermUpdateRequest(BaseModel):
    """编辑意图词请求体（只处理显式字段）。"""

    model_config = ConfigDict(extra="ignore")

    term: str | None = None
    category_id: int | None = Field(default=None, ge=1, le=BIGINT_MAX)
    weight: float | None = None
    is_active: bool | None = None


class IntentTermDraft(BaseModel):
    """试跑用草稿意图词。"""

    model_config = ConfigDict(extra="ignore")

    term: str = Field(min_length=1, max_length=200)
    term_type: Literal["evaluative", "category"]
    category_id: int | None = None
    weight: float = 1.0
    is_active: bool = True


class IntentTermDryrunRequest(BaseModel):
    """意图词表试跑请求（完整草稿词表，不落库）。"""

    model_config = ConfigDict(extra="ignore")

    terms: list[IntentTermDraft] = Field(min_length=1, max_length=2000)


class IntentDryrunSide(BaseModel):
    """意图试跑一侧分布。"""

    by_intent: dict[str, int]


class IntentDryrunSample(BaseModel):
    """意图改判样例（query 截断至 100 字）。"""

    query: str
    before_intent: str
    after_intent: str


class IntentTermDryrunResponse(BaseModel):
    """意图词试跑对比结果。"""

    sample_size: int
    before: IntentDryrunSide
    after: IntentDryrunSide
    changed_count: int
    samples: list[IntentDryrunSample]


class IntentTermExportResponse(BaseModel):
    """当前 DB 意图词表导出。"""

    exported_at: datetime
    terms: list[IntentTermItem]
