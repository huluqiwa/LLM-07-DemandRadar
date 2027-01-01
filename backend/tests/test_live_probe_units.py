"""DR-050 实时联想：查询校验与并行采集单元测试。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.collector.base import FetchError
from app.collector.demand_sources import HttpDemandSource
from app.demand_probe_config import get_demand_probe_config
from app.live_probe_config import get_live_probe_config
from app.services.live_probe import (
    LiveProbeInputError,
    probe_live,
    validate_live_query,
)


def test_validate_live_query() -> None:
    cfg = get_live_probe_config()
    query, key = validate_live_query("  宠物  殡葬 ", cfg)
    assert query == "宠物 殡葬"
    assert key == "宠物 殡葬"


@pytest.mark.parametrize(
    "raw",
    [
        "a",
        "x" * 31,
        "http://example.com",
        "person@example.com",
        "13800138000",
        "110101199001011234",
        "查个人信息",
        "!!!",
    ],
)
def test_validate_live_query_rejects_bad_input(raw: str) -> None:
    with pytest.raises(LiveProbeInputError):
        validate_live_query(raw, get_live_probe_config())


class FakeSource:
    def __init__(
        self, key: str, terms: list[str], *, fail: bool = False, status: int | None = None
    ) -> None:
        self.key = key
        self.label = key
        self.terms = terms
        self.fail = fail
        self.status = status
        self.calls = 0

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        self.calls += 1
        if self.fail:
            raise FetchError("upstream", status_code=self.status)
        return self.terms


async def test_probe_live_partial_and_clean() -> None:
    cfg = get_live_probe_config()
    source = FakeSource("baidu", ["宠物殡葬服务", "宠物殡葬服务", "!!", "宠物火化"])
    failed = FakeSource("360", [], fail=True)
    result = await probe_live([source, failed], client=object(), query="宠物殡葬", config=cfg)
    assert result.degraded is False
    assert result.blocked is False
    assert result.sources == [
        {"source": "baidu", "label": "baidu", "terms": ["宠物殡葬服务", "宠物火化"]}
    ]


async def test_probe_live_all_failed_and_blocked() -> None:
    cfg = get_live_probe_config()
    result = await probe_live(
        [FakeSource("baidu", [], fail=True, status=429)],
        client=object(),
        query="宠物殡葬",
        config=cfg,
    )
    assert result.degraded is True
    assert result.blocked is True
    assert result.sources == []


async def test_real_http_429_marks_blocked() -> None:
    """真实 HttpDemandSource 的 429 路径（fetch_text 重试耗尽）必须触发 blocked。"""
    cfg = get_live_probe_config()
    demand_cfg = get_demand_probe_config()
    settings = demand_cfg.sources["baidu"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    source = HttpDemandSource(
        key="baidu",
        label="百度",
        settings=settings,
        max_results=5,
        max_retries=1,
        timeout_seconds=3,
        backoff_base_seconds=0,
        backoff_max_seconds=0,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await probe_live([source], client=client, query="宠物殡葬", config=cfg)
    assert result.degraded is True
    assert result.blocked is True


async def test_probe_live_empty_sources_returns_degraded() -> None:
    """全部源被配置关闭时返回 degraded，而不是 asyncio.wait([]) 的 500。"""
    result = await probe_live([], client=object(), query="宠物殡葬", config=get_live_probe_config())
    assert result.degraded is True
    assert result.blocked is False
    assert result.sources == []
