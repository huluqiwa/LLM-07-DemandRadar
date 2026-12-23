"""采集器统一契约（说明书 3.4：新渠道只加实现，不改核心）。

- `RawReviewItem`：一条原始评论在采集层的统一形态（索引字段 + 原样 payload + 业务日）；
- `PageResult`：某一页的抓取结果；
- `FetchError`：重试耗尽后的抓取失败，服务层据此判定 partial / degraded。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from httpx import AsyncClient

    from app.models.catalog import Product

#: App Store 评论源的稳定标识（写入 task_state.source / task_run.source）。
APPSTORE_REVIEW_SOURCE = "appstore_review"


@dataclass(frozen=True, slots=True)
class RawReviewItem:
    """一条原始评论。`payload` 原样保存上游条目，不做任何字段改写（原始层只追加）。"""

    source_ref: str
    payload: dict[str, Any]
    review_date: date


@dataclass(frozen=True, slots=True)
class PageResult:
    """一页的抓取结果。`items` 为空表示该产品 RSS 已到末页（提前结束翻页）。"""

    page: int
    items: list[RawReviewItem] = field(default_factory=list)


class FetchError(RuntimeError):
    """一次请求在重试耗尽后仍失败（超时 / 非 200 / 非法 JSON）。"""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ReviewSource(Protocol):
    """评论源协议：新增渠道实现它即可接入 `app/services/collection.py`。"""

    source: str
    max_pages: int
    #: 两次请求之间的礼貌间隔（秒）；0 表示不等待。
    request_interval_seconds: float

    async def fetch_page(self, client: AsyncClient, product: Product, page: int) -> PageResult:
        """抓取某产品第 `page` 页并解析成 `RawReviewItem` 列表；失败抛 `FetchError`。"""
        ...
