"""HTTP 重试 / 指数退避的单元测试（DR-012 超时 10s、重试 3 次、指数退避）。

用 `httpx.MockTransport` 模拟上游状态，monkeypatch `asyncio.sleep` 记录退避序列（不真等）。
"""

from __future__ import annotations

import httpx
import pytest

import app.collector.http as http_mod
from app.collector.base import FetchError
from app.collector.http import fetch_json


@pytest.fixture
def sleep_calls(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """拦截 asyncio.sleep，返回被记录的等待秒数列表。"""
    calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        calls.append(seconds)

    monkeypatch.setattr(http_mod.asyncio, "sleep", fake_sleep)
    return calls


async def test_fetch_json_retries_then_succeeds(sleep_calls: list[float]) -> None:
    """前 2 次 500、第 3 次 200 → 成功；退避为 1s、2s（指数翻倍）。"""
    statuses = [500, 503, 200]
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        code = statuses.pop(0)
        if code == 200:
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(code, json={"error": code})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data = await fetch_json(
            client,
            "https://example.test/reviews",
            max_retries=3,
            backoff_base_seconds=1.0,
            backoff_max_seconds=30.0,
        )

    assert data == {"ok": True}
    assert request_count == 3
    assert sleep_calls == [1.0, 2.0]


async def test_fetch_json_gives_up_after_max_retries(sleep_calls: list[float]) -> None:
    """一直 500 → 总尝试 4 次（1 + 重试 3 次）后抛 FetchError；退避 1、2、4。"""
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(FetchError, match="retries exhausted"):
            await fetch_json(
                client,
                "https://example.test/reviews",
                max_retries=3,
                backoff_base_seconds=1.0,
                backoff_max_seconds=30.0,
            )

    assert request_count == 4
    assert sleep_calls == [1.0, 2.0, 4.0]


async def test_fetch_json_no_retry_on_4xx(sleep_calls: list[float]) -> None:
    """404 这类不可重试状态：只请求 1 次、不等待、立刻抛 FetchError（带 status_code）。"""
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(FetchError) as exc_info:
            await fetch_json(
                client,
                "https://example.test/reviews",
                max_retries=3,
                backoff_base_seconds=1.0,
                backoff_max_seconds=30.0,
            )

    assert request_count == 1
    assert sleep_calls == []
    assert exc_info.value.status_code == 404


async def test_fetch_json_retries_on_timeout(sleep_calls: list[float]) -> None:
    """第一次超时、第二次 200 → 重试后成功；退避 1s。"""
    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json=[1, 2, 3])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data = await fetch_json(
            client,
            "https://example.test/reviews",
            max_retries=3,
            backoff_base_seconds=1.0,
            backoff_max_seconds=30.0,
        )

    assert data == [1, 2, 3]
    assert request_count == 2
    assert sleep_calls == [1.0]


async def test_fetch_json_backoff_capped(sleep_calls: list[float]) -> None:
    """退避封顶：base=10、max=15 时等待序列为 10、15、15。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(FetchError):
            await fetch_json(
                client,
                "https://example.test/reviews",
                max_retries=3,
                backoff_base_seconds=10.0,
                backoff_max_seconds=15.0,
            )

    assert sleep_calls == [10.0, 15.0, 15.0]


async def test_fetch_text_retry_exhausted_keeps_429_status(sleep_calls: list[float]) -> None:
    """DR-050：429 重试耗尽后 FetchError 仍带 status_code，实时链路才能触发熔断。"""
    from app.collector.http import fetch_text

    request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(429, text="rate limited")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(FetchError) as caught:
            await fetch_text(
                client,
                "https://example.test/suggest",
                max_retries=1,
                backoff_base_seconds=0.1,
                backoff_max_seconds=1.0,
            )
    assert caught.value.status_code == 429
    assert request_count == 2
