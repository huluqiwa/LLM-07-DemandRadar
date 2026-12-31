"""百度联想词采集器（DR-046）：公开 suggest 接口，只读取公开联想结果。

端点由 `config/collector.yaml` 的 `suggest.endpoint` 提供（含 `{seed}` 占位），
响应兼容 `{"g":[{"q":...}]}` 与 `{"s":[...]}` 两种公开形态；不采集任何登录态内容。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote

from app.collector.base import FetchError
from app.collector.config import SuggestSettings
from app.collector.http import fetch_json

if TYPE_CHECKING:
    from httpx import AsyncClient

logger = logging.getLogger(__name__)


class SuggestSource(Protocol):
    """联想词源协议：新增渠道实现 `fetch_seed` 即可。"""

    source: str
    timeout_seconds: float
    request_interval_seconds: float
    max_results_per_seed: int

    async def fetch_seed(self, client: AsyncClient, seed: str) -> list[str]:
        """抓取一个种子的联想词列表；失败抛 FetchError。"""
        ...


def parse_suggest_response(data: Any, *, limit: int) -> list[str]:
    """把公开联想接口响应解析为去重后的词条列表。"""
    terms: list[str] = []
    if isinstance(data, dict):
        items = data.get("g")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    value = item.get("q")
                    if isinstance(value, str) and value.strip():
                        terms.append(value.strip())
        if not terms:
            raw = data.get("s")
            if isinstance(raw, list):
                terms.extend(item.strip() for item in raw if isinstance(item, str) and item.strip())
    cleaned: list[str] = []
    for term in terms:
        if term and term not in cleaned:
            cleaned.append(term)
        if len(cleaned) >= limit:
            break
    return cleaned


class BaiduSuggestSource:
    """百度联想词源（公开接口，JSON）。"""

    source = "suggest_baidu"

    def __init__(self, settings: SuggestSettings) -> None:
        self._settings = settings
        self.timeout_seconds = settings.timeout_seconds
        self.request_interval_seconds = settings.request_interval_seconds
        self.max_results_per_seed = settings.max_results_per_seed

    async def fetch_seed(self, client: AsyncClient, seed: str) -> list[str]:
        """抓取一个种子的联想词；HTTP/JSON/结构异常统一抛 FetchError。"""
        url = self._settings.endpoint.replace("{seed}", quote(seed))
        try:
            data = await fetch_json(
                client,
                url,
                max_retries=self._settings.max_retries,
                backoff_base_seconds=self._settings.backoff_base_seconds,
                backoff_max_seconds=self._settings.backoff_max_seconds,
                headers={"User-Agent": self._settings.user_agent, "Accept": "application/json"},
            )
        except FetchError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一为采集失败
            raise FetchError(f"suggest request failed: {type(exc).__name__}") from exc
        return parse_suggest_response(data, limit=self._settings.max_results_per_seed)
