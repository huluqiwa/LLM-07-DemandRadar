"""DR-047 采集目录纯函数与 Search 解析测试。"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest

from app.catalog_config import CatalogConfig, get_catalog_config
from app.collector.appstore import parse_search_results, search_apps
from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.services.catalog import CatalogError, _clean_query, _sample_from_items


def _item(day: date) -> object:
    class _Review:
        review_date = day

    return _Review()


def test_parse_search_results_filters_and_limits() -> None:
    """只保留有 trackId/名称的 software，最多 limit 条。"""
    data = {
        "results": [
            {
                "trackId": 1,
                "trackName": "网盘甲",
                "kind": "software",
                "sellerName": "卖家",
                "averageUserRating": 4.2,
                "userRatingCount": 100,
            },
            {"trackId": 2, "trackName": "", "kind": "software"},
            {"trackId": 3, "trackName": "非软件", "kind": "music"},
            {"trackName": "缺编号", "kind": "software"},
            {"trackId": 4, "trackName": "网盘乙", "kind": "software"},
        ]
    }
    items = parse_search_results(data, limit=10)
    assert [item["track_id"] for item in items] == [1, 4]
    assert items[0]["avg_rating"] == 4.2
    assert len(parse_search_results(data, limit=1)) == 1
    assert parse_search_results(None, limit=10) == []


def test_sample_caps_at_page_size() -> None:
    """第 1 页 50 条全在窗口内显示 50+；有更旧条目则精确计数。"""
    today = date.today()
    full = [_item(today - timedelta(days=1)) for _ in range(50)]
    sample = _sample_from_items(full, since=today - timedelta(days=30))
    assert sample.reviews_30d == 50
    assert sample.capped is True

    mixed = [_item(today - timedelta(days=1)) for _ in range(49)] + [
        _item(today - timedelta(days=60))
    ]
    sample = _sample_from_items(mixed, since=today - timedelta(days=30))
    assert sample.reviews_30d == 49
    assert sample.capped is False
    assert sample.coverage_start == today - timedelta(days=60)


def test_query_validation() -> None:
    """搜索词非空、长度受限、拒绝控制字符。"""
    cfg = get_catalog_config()
    assert _clean_query("  网盘  ", cfg) == "网盘"
    with pytest.raises(CatalogError) as exc:
        _clean_query("   ", cfg)
    assert exc.value.code == "invalid_query"
    with pytest.raises(CatalogError):
        _clean_query("x" * (cfg.query_max_chars + 1), cfg)


async def test_search_apps_encodes_term_and_url() -> None:
    """Search 端点由配置提供，种子必须 URL 编码。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"results": [{"trackId": 9, "trackName": "网盘"}]})

    settings = get_collector_config().appstore
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await search_apps(client, "网盘 搜索", settings, limit=5)
    assert items[0]["track_id"] == 9
    assert "%E7%BD%91%E7%9B%98%20%E6%90%9C%E7%B4%A2" in seen[0]
    assert "limit=5" in seen[0]


async def test_search_apps_requires_search_url() -> None:
    """未配置 search_url 时明确失败，不访问未知端点。"""
    settings = get_collector_config().appstore.model_copy(update={"search_url": None})
    async with httpx.AsyncClient() as client:
        with pytest.raises(FetchError):
            await search_apps(client, "网盘", settings, limit=5)


def test_catalog_config_validation() -> None:
    """配置默认值合法；分页上限关系被校验。"""
    cfg = get_catalog_config()
    assert cfg.search_limit == 10
    raw = cfg.model_dump()
    raw["list_page_size"] = 200
    raw["list_max_page_size"] = 100
    with pytest.raises(ValueError):
        CatalogConfig.model_validate(raw)
