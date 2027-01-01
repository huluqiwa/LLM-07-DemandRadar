"""带超时 / 重试 / 指数退避的 JSON GET（说明书 3.5）。

重试条件：超时、连接错误、HTTP 429 / 5xx；其他 4xx 直接失败（重试无意义）。
退避序列：base × 2^attempt，封顶 backoff_max（默认 1s → 2s → 4s）。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.collector.base import FetchError

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


async def fetch_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_retries: int,
    backoff_base_seconds: float,
    backoff_max_seconds: float,
    headers: dict[str, str] | None = None,
) -> Any:
    """GET `url` 并返回解析后的 JSON。

    参数:
        client: 调用方持有的 httpx.AsyncClient（统一连接池与超时）。
        url: 完整请求地址。
        max_retries: 失败后最多重试次数（总尝试 = 1 + max_retries）。
        backoff_base_seconds: 第一次重试前的等待秒数，之后每次翻倍。
        backoff_max_seconds: 单次等待上限。
        headers: 附加请求头（如 User-Agent）。
    返回:
        解析后的 JSON 对象。
    异常:
        FetchError: 重试耗尽，或遇到不可重试的 4xx、非法 JSON。
    """
    attempts = max_retries + 1
    delay = backoff_base_seconds
    last_error = "unknown"
    last_status: int | None = None
    for attempt in range(1, attempts + 1):
        try:
            resp = await client.get(url, headers=headers)
        except httpx.TimeoutException:
            last_error = f"timeout: {url}"
        except httpx.HTTPError as exc:
            last_error = f"http error: {exc}"
        else:
            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError as exc:
                    raise FetchError(f"invalid json: {url}") from exc
            if resp.status_code not in _RETRYABLE_STATUS:
                raise FetchError(
                    f"unexpected status {resp.status_code}: {url}",
                    status_code=resp.status_code,
                )
            last_status = resp.status_code
            last_error = f"status {resp.status_code}: {url}"
        if attempt < attempts:
            logger.warning(
                "fetch failed (attempt %d/%d): %s; retry in %.1fs",
                attempt,
                attempts,
                last_error,
                delay,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, backoff_max_seconds)
    raise FetchError(
        f"retries exhausted ({attempts} attempts): {last_error}",
        status_code=last_status,
    )


async def fetch_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    encoding: str = "utf-8",
    max_retries: int,
    backoff_base_seconds: float,
    backoff_max_seconds: float,
    headers: dict[str, str] | None = None,
    request_timeout: float | None = None,
) -> str:
    """GET 并解码文本（支持搜狗等非 UTF-8 响应），重试语义与 fetch_json 一致。"""
    attempts = max_retries + 1
    delay = backoff_base_seconds
    last_error = "unknown"
    last_status: int | None = None
    for attempt in range(1, attempts + 1):
        try:
            if request_timeout is None:
                resp = await client.get(url, headers=headers)
            else:
                resp = await client.get(url, headers=headers, timeout=request_timeout)
        except httpx.TimeoutException:
            last_error = f"timeout: {url}"
        except httpx.HTTPError as exc:
            last_error = f"http error: {exc}"
        else:
            if resp.status_code == 200:
                try:
                    return resp.content.decode(encoding, errors="replace")
                except LookupError as exc:
                    raise FetchError(f"unknown encoding {encoding}: {url}") from exc
            if resp.status_code not in _RETRYABLE_STATUS:
                raise FetchError(
                    f"unexpected status {resp.status_code}: {url}",
                    status_code=resp.status_code,
                )
            last_status = resp.status_code
            last_error = f"status {resp.status_code}: {url}"
        if attempt < attempts:
            logger.warning(
                "fetch text failed (attempt %d/%d): %s; retry in %.1fs",
                attempt,
                attempts,
                last_error,
                delay,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, backoff_max_seconds)
    raise FetchError(
        f"retries exhausted ({attempts} attempts): {last_error}",
        status_code=last_status,
    )
