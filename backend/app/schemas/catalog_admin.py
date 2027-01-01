"""DR-047 采集目录后台接口结构。"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field, model_validator


class CatalogSample(BaseModel):
    """候选/产品的近期样本摘要。"""

    reviews_30d: int | None = None
    capped: bool = False
    coverage_start: date | None = None
    coverage_end: date | None = None
    source: str = "rss_page1"


class CatalogSearchItem(BaseModel):
    """一个 App Store 搜索候选。"""

    track_id: int
    name: str
    seller: str | None = None
    bundle_id: str | None = None
    avg_rating: float | None = None
    rating_count: int | None = None
    artwork_url: str | None = None
    already_added_product_id: int | None = None
    collect_enabled: bool | None = None
    sample: CatalogSample | None = None
    sample_error: str | None = None


class CatalogSearchResponse(BaseModel):
    """搜索响应；外部源失败时 items 为空并带 error。"""

    items: list[CatalogSearchItem]
    error: str | None = None


class CatalogCategoryItem(BaseModel):
    """品类下拉项。"""

    code: str
    name: str
    is_active: bool


class CatalogProductItem(BaseModel):
    """目录产品行。"""

    id: int
    track_id: int
    name: str
    category_code: str | None = None
    category_name: str | None = None
    collect_enabled: bool
    is_active: bool
    avg_rating: float | None = None
    rating_count: int | None = None
    coverage_start: date | None = None
    coverage_end: date | None = None
    last_collected_at: datetime | None = None
    last_collect_status: str
    last_collect_error: str | None = None


class CatalogListResponse(BaseModel):
    """目录列表。"""

    items: list[CatalogProductItem]
    page: int
    size: int
    total: int
    total_pages: int


class CatalogAddRequest(BaseModel):
    """收录目录请求。"""

    track_id: int = Field(gt=0)
    category_code: str = Field(min_length=1, max_length=50)
    aliases: list[str] = Field(default_factory=list, max_length=10)
    note: str | None = Field(default=None, max_length=200)
    confirm_sparse: bool = False


class CatalogAddResponse(BaseModel):
    """收录目录响应；created=false 表示已存在。"""

    created: bool
    product: CatalogProductItem
    backfill_task_id: int | None = None


class CatalogUpdateRequest(BaseModel):
    """改品类/启停/备注；至少提供一个字段。"""

    category_code: str | None = Field(default=None, max_length=50)
    collect_enabled: bool | None = None
    note: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _validate(self) -> CatalogUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("至少提供一个要修改的字段")
        return self


class CatalogBackfillResponse(BaseModel):
    """重试补采响应。"""

    task_run_id: int
    product_id: int
    status: str
