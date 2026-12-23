"""采集器包：统一契约（base）、HTTP 重试（http）、配置（config）与各渠道实现。

新增渠道（小红书 / 抖音 / 知乎，说明书 3.4 架构预留）只需新增一个实现 `ReviewSource` 的模块，
不改 `app/services/collection.py`。
"""

from app.collector.base import (
    APPSTORE_REVIEW_SOURCE,
    FetchError,
    PageResult,
    RawReviewItem,
    ReviewSource,
)

__all__ = [
    "APPSTORE_REVIEW_SOURCE",
    "FetchError",
    "PageResult",
    "RawReviewItem",
    "ReviewSource",
]
