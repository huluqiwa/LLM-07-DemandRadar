"""DR-048 公开搜索联想源：百度/360/搜狗/B 站（只读、免登录）。"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Protocol

from app.collector.base import FetchError
from app.collector.config import get_collector_config
from app.collector.http import fetch_text
from app.demand_probe_config import DemandProbeConfig, DemandSourceConfig

logger = logging.getLogger(__name__)

_BAIDU_JSONP = re.compile(r"window\.baidu\.sug\((.*)\)\s*;?\s*$", re.S)
_BAIDU_ARRAY = re.compile(r"(?:^|[{,])\s*[\"']?s[\"']?\s*:\s*(\[)", re.S)
_SOGOU_JSONP = re.compile(r"window\.sogou\.sug\((.*)\)\s*;?\s*$", re.S)


class DemandSuggestSource(Protocol):
    """一个公开联想源；返回去重后的词条（顺序即排名）。"""

    key: str
    label: str

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        """抓取一个种子；失败抛 FetchError。"""
        ...


def parse_baidu_jsonp(text: str, *, limit: int) -> list[str]:
    """解析百度 JSONP；官方返回的是 JS 对象字面量（键名无引号），按 `s` 数组解码。"""
    match = _BAIDU_JSONP.search(text.strip())
    if not match:
        raise FetchError("invalid baidu jsonp shape")
    body = match.group(1)
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    values = payload.get("s") if isinstance(payload, dict) else None
    if not isinstance(values, list):
        array_match = _BAIDU_ARRAY.search(body)
        if not array_match:
            raise FetchError("invalid baidu payload: missing s array")
        try:
            values, _ = json.JSONDecoder().raw_decode(body[array_match.start(1) :])
        except ValueError as exc:
            raise FetchError("invalid baidu s array") from exc
    return _unique_strings(values, limit)


def parse_360(payload: Any, *, limit: int) -> list[str]:
    """解析 360 `result[].word`；结构异常抛 FetchError 以触发 partial。"""
    values = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(values, list):
        raise FetchError("invalid 360 payload: missing result list")
    return _unique_strings([item.get("word") for item in values if isinstance(item, dict)], limit)


def parse_sogou_jsonp(text: str, *, limit: int) -> list[str]:
    """解析搜狗 JSONP `window.sogou.sug(["seed",[...]], -1)`；忽略尾部参数。"""
    match = _SOGOU_JSONP.search(text.strip())
    if not match:
        raise FetchError("invalid sogou jsonp shape")
    try:
        payload, _ = json.JSONDecoder().raw_decode(match.group(1).lstrip())
    except ValueError as exc:
        raise FetchError("invalid sogou payload") from exc
    values = payload[1] if isinstance(payload, list) and len(payload) > 1 else None
    if not isinstance(values, list):
        raise FetchError("invalid sogou payload: missing suggestions list")
    return _unique_strings(values, limit)


def parse_bilibili(payload: Any, *, limit: int) -> list[str]:
    """解析 B 站 `result.tag[].term`；结构异常抛 FetchError 以触发 partial。"""
    result = payload.get("result") if isinstance(payload, dict) else None
    tags = result.get("tag") if isinstance(result, dict) else None
    if not isinstance(tags, list):
        raise FetchError("invalid bilibili payload: missing result.tag list")
    return _unique_strings([item.get("term") for item in tags if isinstance(item, dict)], limit)


def _unique_strings(values: Any, limit: int) -> list[str]:
    """去空白/去重/截断；非字符串项忽略。"""
    if not isinstance(values, list):
        return []
    result: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


@dataclass(slots=True)
class HttpDemandSource:
    """按配置调用公开联想接口的通用源。"""

    key: str
    label: str
    settings: DemandSourceConfig
    max_results: int
    max_retries: int
    timeout_seconds: float
    backoff_base_seconds: float
    backoff_max_seconds: float

    async def fetch_seed(self, client: Any, seed: str) -> list[str]:
        url = self.settings.endpoint.replace("{seed}", _quote(seed))
        try:
            text = await fetch_text(
                client,
                url,
                encoding=self.settings.encoding,
                max_retries=self.max_retries,
                request_timeout=self.timeout_seconds,
                backoff_base_seconds=self.backoff_base_seconds,
                backoff_max_seconds=self.backoff_max_seconds,
                headers={
                    "User-Agent": _user_agent(),
                    "Accept": "application/json,text/javascript,*/*",
                },
            )
        finally:
            # 公开联想源不应有登录态；清掉响应可能写入的 Cookie，避免跨请求回发。
            client.cookies.clear()
        mode = self.settings.mode
        if mode == "baidu_jsonp":
            return parse_baidu_jsonp(text, limit=self.max_results)
        if mode == "sogou_jsonp":
            return parse_sogou_jsonp(text, limit=self.max_results)
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise FetchError(f"invalid suggest json: {self.key}") from exc
        if mode == "json_360":
            return parse_360(payload, limit=self.max_results)
        if mode == "json_bilibili":
            return parse_bilibili(payload, limit=self.max_results)
        raise FetchError(f"unsupported suggest mode: {mode}")


def _quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


def _user_agent() -> str:
    return get_collector_config().appstore.user_agent


def build_demand_sources(config: DemandProbeConfig) -> list[DemandSuggestSource]:
    """按配置构造启用的公开联想源。"""
    sources: list[DemandSuggestSource] = []
    for key, settings in config.sources.items():
        if not settings.enabled:
            continue
        sources.append(
            HttpDemandSource(
                key=key,
                label=settings.label,
                settings=settings,
                max_results=config.max_results_per_source,
                max_retries=config.max_retries,
                timeout_seconds=config.request_timeout_seconds,
                backoff_base_seconds=config.backoff_base_seconds,
                backoff_max_seconds=config.backoff_max_seconds,
            )
        )
    return sources
