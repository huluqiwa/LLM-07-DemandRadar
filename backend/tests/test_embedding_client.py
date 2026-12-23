"""bge-m3 嵌入客户端的单元测试（httpx.MockTransport，不连真实服务）。

覆盖：请求形状、维度与条数校验、重试（5xx/超时）与不重试（4xx）、批大小上限。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.embedding import DIMENSION, EmbeddingClient, EmbeddingError

VEC = [0.01] * DIMENSION


def _make(
    handler,
    *,
    max_retries: int = 2,
    batch_size: int = 8,
    timeout_seconds: float = 5.0,
) -> EmbeddingClient:
    """用 MockTransport 构造一个不 sleep 的客户端。"""
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport)
    return EmbeddingClient(
        endpoint="http://embed.test:80",
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        backoff_base_seconds=0.001,
        backoff_max_seconds=0.002,
        batch_size=batch_size,
        client=http_client,
    )


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    """重试退避不真等。"""

    async def _noop(_: float) -> None:
        return None

    monkeypatch.setattr("app.embedding.asyncio.sleep", _noop)


async def test_embed_posts_inputs_and_returns_vectors() -> None:
    """POST {endpoint}/embed，body 含 inputs 与 truncate=true；返回 2×1024 向量。"""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.read().decode("utf-8")
        return httpx.Response(200, json=[VEC, VEC])

    embedder = _make(handler)
    vectors = await embedder.embed(["广告太多", "闪退"])
    assert seen["url"] == "http://embed.test/embed"  # httpx 默认端口不写入 URL
    sent = json.loads(seen["body"])
    assert sent == {"inputs": ["广告太多", "闪退"], "truncate": True}
    assert len(vectors) == 2
    assert len(vectors[0]) == DIMENSION
    await embedder.aclose()


async def test_embed_empty_input_returns_empty_without_request() -> None:
    """空输入不发请求。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=[])

    embedder = _make(handler)
    assert await embedder.embed([]) == []
    assert calls == 0
    await embedder.aclose()


async def test_embed_rejects_wrong_count_and_dimension() -> None:
    """服务返回条数不符或维度不是 1024 → EmbeddingError（绝不写零向量占位）。"""

    def wrong_count(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[VEC])

    with pytest.raises(EmbeddingError):
        await _make(wrong_count).embed(["a", "b"])

    def wrong_dim(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[[0.1] * 8])

    with pytest.raises(EmbeddingError):
        await _make(wrong_dim).embed(["a"])


async def test_embed_retries_on_5xx_then_succeeds() -> None:
    """5xx 重试：第 1 次 503，第 2 次 200 → 成功，且请求了 2 次。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json=[VEC])

    embedder = _make(handler, max_retries=2)
    assert await embedder.embed(["a"]) == [VEC]
    assert calls == 2
    await embedder.aclose()


async def test_embed_raises_after_retries_exhausted() -> None:
    """连续 5xx 重试 2 次（共 3 次尝试）后抛 EmbeddingError。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="busy")

    embedder = _make(handler, max_retries=2)
    with pytest.raises(EmbeddingError):
        await embedder.embed(["a"])
    assert calls == 3
    await embedder.aclose()


async def test_embed_retries_on_timeout() -> None:
    """超时与连接错误按可重试处理。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    embedder = _make(handler, max_retries=2)
    with pytest.raises(EmbeddingError):
        await embedder.embed(["a"])
    await embedder.aclose()


async def test_embed_does_not_retry_on_4xx() -> None:
    """4xx 是请求本身的问题，不重试（只请求 1 次）。"""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(422, text="bad input")

    embedder = _make(handler, max_retries=2)
    with pytest.raises(EmbeddingError):
        await embedder.embed(["a"])
    assert calls == 1
    await embedder.aclose()


async def test_embed_rejects_batch_over_limit() -> None:
    """批大小超过配置上限（8）→ ValueError；构造时 batch_size 越界也报错。"""
    embedder = _make(lambda request: httpx.Response(200, json=[]), batch_size=8)
    with pytest.raises(ValueError):
        await embedder.embed(["x"] * 9)
    await embedder.aclose()

    with pytest.raises(ValueError):
        _make(lambda request: httpx.Response(200, json=[]), batch_size=9)
