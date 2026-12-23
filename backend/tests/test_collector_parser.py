"""App Store RSS 解析与业务日换算的单元测试（DR-012 日期口径 / 解析容错）。"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest

from app.collector.appstore import AppStoreReviewSource, parse_review_entries
from app.collector.base import FetchError
from app.collector.config import AppStoreSettings
from app.models.catalog import Product
from app.pipeline.normalize import to_business_date


def _entry(review_id: str, rating: str, updated: str) -> dict[str, Any]:
    """对齐真实 RSS 条目结构的最小样例。"""
    return {
        "author": {"name": {"label": "某用户"}},
        "updated": {"label": updated},
        "im:rating": {"label": rating},
        "im:version": {"label": "2.0.0"},
        "id": {"label": review_id},
        "title": {"label": "标题"},
        "content": {"label": "正文"},
    }


def test_parse_entries_skips_non_review() -> None:
    """混入应用信息条目 / 缺字段 / 非字典时跳过；有效条目抽成 RawReviewItem 且 payload 原样。"""
    valid = _entry("14944214530", "5", "2026-12-22T01:14:44-07:00")
    entries: list[Any] = [
        {"im:name": {"label": "团团记账"}, "id": {"label": "6449834812"}},  # 无 im:rating
        valid,
        {"im:rating": {"label": "1"}, "updated": {"label": "2026-12-20T00:00:00-07:00"}},  # 无 id
        "not-a-dict",
    ]
    items = parse_review_entries(entries, tz_name="Asia/Shanghai")
    assert len(items) == 1
    assert items[0].source_ref == "14944214530"
    assert items[0].payload is valid
    assert items[0].review_date == date(2026, 12, 22)


def test_parse_entries_skips_bad_timestamp() -> None:
    """时间串非法或无时区的条目被跳过，不抛异常。"""
    entries = [
        _entry("r1", "1", "not-a-date"),
        _entry("r2", "1", "2026-12-20T10:00:00"),  # 缺时区
    ]
    assert parse_review_entries(entries, tz_name="Asia/Shanghai") == []


def test_to_business_date_crosses_day() -> None:
    """GWT-1 日期口径：美西 22:30 换算到 UTC+8 已是次日。"""
    assert to_business_date("2026-12-11T22:30:00-07:00") == date(2026, 12, 12)
    assert to_business_date("2026-12-22T01:14:44-07:00") == date(2026, 12, 22)
    # 边界：美西 08:59:59 → UTC+8 23:59:59 仍是当天；09:00:00 → 次日 00:00
    assert to_business_date("2026-12-11T08:59:59-07:00") == date(2026, 12, 11)
    assert to_business_date("2026-12-11T09:00:00-07:00") == date(2026, 12, 12)


def test_to_business_date_requires_timezone() -> None:
    """无时区的时间串必须报错（不能默认为 UTC 或本地时区）。"""
    with pytest.raises(ValueError):
        to_business_date("2026-12-11T22:30:00")


def _settings(**overrides: Any) -> AppStoreSettings:
    """最小可用的 App Store 采集配置（URL 指向 example.test，由 MockTransport 拦截）。"""
    base: dict[str, Any] = {
        "country": "cn",
        "review_rss_url": "https://example.test/{country}/rss/{page}/{track_id}",
        "lookup_url": "https://example.test/lookup?country={country}&id={track_id}",
        "max_pages": 5,
        "request_timeout_seconds": 10,
        "max_retries": 0,
        "backoff_base_seconds": 0,
        "backoff_max_seconds": 0.001,
        "request_interval_seconds": 0,
        "user_agent": "test-ua",
    }
    base.update(overrides)
    return AppStoreSettings.model_validate(base)


async def test_fetch_page_empty_first_page_is_failure() -> None:
    """实测：Apple 对限流/无评论返回 HTTP 200 + 空 feed；第 1 页为空必须当失败，不能当末页。"""
    product = Product(itunes_track_id=6449834812, name="团团记账")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/1/6449834812"):
            return httpx.Response(200, json={"feed": {"title": {"label": "空"}}})
        return httpx.Response(
            200, json={"feed": {"entry": [_entry("r1", "5", "2026-12-20T10:00:00-07:00")]}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = AppStoreReviewSource(_settings())
        with pytest.raises(FetchError, match="empty review feed on page 1"):
            await source.fetch_page(client, product, 1)
        # 第 2 页为空 → 正常末页（不抛错）
        page2 = await source.fetch_page(client, Product(itunes_track_id=1, name="x"), 2)
        assert page2.items and len(page2.items) == 1


async def test_fetch_page_parses_entries_with_ua() -> None:
    """正常页：解析出 RawReviewItem；请求带配置里的 User-Agent。"""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(
            200,
            json={
                "feed": {
                    "entry": [
                        _entry("14944214530", "1", "2026-12-22T01:14:44-07:00"),
                        {"im:name": {"label": "app info"}},
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = AppStoreReviewSource(_settings())
        page = await source.fetch_page(client, Product(itunes_track_id=6449834812, name="x"), 1)

    assert [i.source_ref for i in page.items] == ["14944214530"]
    assert page.items[0].review_date == date(2026, 12, 22)
    assert seen.get("user-agent") == "test-ua"
