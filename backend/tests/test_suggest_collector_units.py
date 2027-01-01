"""DR-046 百度联想采集器 HTTP 层测试：URL 编码、重试、结构异常与超时映射。"""

from __future__ import annotations

import httpx
import pytest

from app.collector.base import FetchError
from app.collector.config import SuggestSettings
from app.collector.suggest import BaiduSuggestSource


def _settings(**overrides: object) -> SuggestSettings:
    raw: dict[str, object] = {
        "endpoint": "https://example.invalid/suggest?wd={seed}",
        "timeout_seconds": 1,
        "max_retries": 1,
        "backoff_base_seconds": 0,
        "backoff_max_seconds": 0.001,
        "request_interval_seconds": 0,
        "max_seeds": 10,
        "max_results_per_seed": 5,
        "max_consecutive_failures": 3,
        "user_agent": "test",
    }
    raw.update(overrides)
    return SuggestSettings.model_validate(raw)


async def test_fetch_seed_url_encodes_seed_and_parses() -> None:
    """种子必须 URL 编码；g[].q 正常解析。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"g": [{"q": "记账 广告"}, {"q": "记账 会员"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = BaiduSuggestSource(_settings())
        terms = await source.fetch_seed(client, "记账 广告")
    assert terms == ["记账 广告", "记账 会员"]
    assert "%E8%AE%B0%E8%B4%A6%20%E5%B9%BF%E5%91%8A" in seen[0]


async def test_fetch_seed_retries_retryable_status() -> None:
    """429 按配置重试一次后成功。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"s": ["甲"]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = BaiduSuggestSource(_settings())
        assert await source.fetch_seed(client, "品类") == ["甲"]
    assert calls == 2


async def test_fetch_seed_invalid_json_raises_fetch_error() -> None:
    """200 但非 JSON 视为采集失败。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = BaiduSuggestSource(_settings())
        with pytest.raises(FetchError):
            await source.fetch_seed(client, "品类")


async def test_fetch_seed_timeout_raises_fetch_error() -> None:
    """网络超时重试耗尽后映射为 FetchError。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = BaiduSuggestSource(_settings(max_retries=0))
        with pytest.raises(FetchError):
            await source.fetch_seed(client, "品类")
