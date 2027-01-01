"""App Store 评论 RSS 与 iTunes lookup 采集器实现。

端点（2026-12-23 实测可用）：
`https://itunes.apple.com/cn/rss/customerreviews/page=<page>/id=<trackId>/sortby=mostrecent/json`
返回 `{"feed": {"entry": [...]}}`；每条评论含 `id.label`（评论 id）、`updated.label`
（带 -07:00 的 ISO 时间）、`im:rating.label`、`im:version.label`、`content.label` 等。
`im:rating` / `id` / `updated` 任一缺失的条目不是用户评论（如应用信息条目），跳过。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.collector.base import APPSTORE_REVIEW_SOURCE, FetchError, PageResult, RawReviewItem
from app.collector.config import AppStoreSettings
from app.collector.http import fetch_json
from app.pipeline.normalize import to_business_date

if TYPE_CHECKING:
    from httpx import AsyncClient

    from app.models.catalog import Product

logger = logging.getLogger(__name__)


def _label(entry: dict[str, Any], key: str) -> str | None:
    """取 Apple 的 `{"label": ...}` 包裹字段；兼容直接给字符串；缺失返回 None。"""
    value = entry.get(key)
    if isinstance(value, dict):
        label = value.get("label")
        if isinstance(label, str) and label.strip():
            return label
        return None
    if isinstance(value, str) and value.strip():
        return value
    return None


def parse_review_entries(raw_entries: list[Any], *, tz_name: str) -> list[RawReviewItem]:
    """把 RSS `feed.entry` 数组解析成 `RawReviewItem`。

    参数:
        raw_entries: 上游 JSON 的 `feed.entry` 数组（元素可能是任意 JSON 值）。
        tz_name: 业务时区名（UTC+8 业务日）。
    返回:
        有效评论列表；`payload` 原样保留该条 entry，不改字段、不删字段。
    """
    items: list[RawReviewItem] = []
    skipped = 0
    for entry in raw_entries:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        rating = _label(entry, "im:rating")
        review_id = _label(entry, "id")
        updated = _label(entry, "updated")
        if not rating or not review_id or not updated:
            skipped += 1
            continue
        try:
            review_date = to_business_date(updated, tz_name=tz_name)
        except ValueError:
            skipped += 1
            logger.warning(
                "skip entry with bad updated timestamp: id=%s updated=%r", review_id, updated
            )
            continue
        items.append(RawReviewItem(source_ref=review_id, payload=entry, review_date=review_date))
    if skipped:
        logger.info("parse_review_entries: %d valid, %d skipped", len(items), skipped)
    return items


class AppStoreReviewSource:
    """App Store 评论源：实现 `ReviewSource` 协议。"""

    source = APPSTORE_REVIEW_SOURCE

    def __init__(self, settings: AppStoreSettings, *, tz_name: str = "Asia/Shanghai") -> None:
        self._settings = settings
        self._tz_name = tz_name
        self.max_pages = settings.max_pages
        self.request_interval_seconds = settings.request_interval_seconds

    def _headers(self) -> dict[str, str]:
        """伪装浏览器 UA（说明书 DR-012 范围）。"""
        return {"User-Agent": self._settings.user_agent, "Accept": "application/json"}

    async def fetch_page(self, client: AsyncClient, product: Product, page: int) -> PageResult:
        """抓取某产品第 `page` 页评论 RSS 并解析。

        参数:
            client: httpx 异步客户端（超时由调用方设置）。
            product: 产品行（使用 `itunes_track_id`）。
            page: 页码（1 起）。
        异常:
            FetchError: 请求失败（重试耗尽 / 不可重试 4xx / 非法 JSON）。
        """
        url = self._settings.review_rss_url.format(
            country=self._settings.country, page=page, track_id=product.itunes_track_id
        )
        data = await fetch_json(
            client,
            url,
            max_retries=self._settings.max_retries,
            backoff_base_seconds=self._settings.backoff_base_seconds,
            backoff_max_seconds=self._settings.backoff_max_seconds,
            headers=self._headers(),
        )
        feed = data.get("feed") if isinstance(data, dict) else None
        entries = feed.get("entry") if isinstance(feed, dict) else None
        if not entries:
            items: list[RawReviewItem] = []
        elif not isinstance(entries, list):
            items = parse_review_entries([entries], tz_name=self._tz_name)
        else:
            items = parse_review_entries(entries, tz_name=self._tz_name)
        if page == 1 and not items:
            # 实测（2026-12-24）：Apple 对"限流 / 无评论"会返回 HTTP 200 + 空 feed（约 865 字节）。
            # 第 1 页就为空不能当作"正常末页"，否则会被误判为 success 且 0 新增；按失败页处理。
            raise FetchError(
                f"empty review feed on page 1 (疑似限流或该产品无评论): "
                f"track_id={product.itunes_track_id}"
            )
        return PageResult(page=page, items=items)


async def lookup_product(
    client: AsyncClient, track_id: int, settings: AppStoreSettings
) -> dict[str, Any]:
    """iTunes lookup：按 trackId 取应用元数据（CLI `products add` 使用）。

    参数:
        client: httpx 异步客户端。
        track_id: App Store 的 trackId。
        settings: App Store 采集配置。
    返回:
        lookup 返回的第一条 result 字典。
    异常:
        FetchError: 请求失败或 lookup 无结果。
    """
    url = settings.lookup_url.format(country=settings.country, track_id=track_id)
    data = await fetch_json(
        client,
        url,
        max_retries=settings.max_retries,
        backoff_base_seconds=settings.backoff_base_seconds,
        backoff_max_seconds=settings.backoff_max_seconds,
        headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
    )
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or not results:
        raise FetchError(f"itunes lookup 无结果: track_id={track_id}")
    first = results[0]
    if not isinstance(first, dict):
        raise FetchError(f"itunes lookup 返回结构异常: track_id={track_id}")
    return first


async def lookup_products(
    client: AsyncClient, track_ids: list[int], settings: AppStoreSettings
) -> list[dict[str, Any]]:
    """批量 iTunes lookup（id 逗号分隔），返回 result 字典列表。

    参数:
        client: httpx 异步客户端。
        track_ids: 要查询的 trackId 列表（1..200）。
        settings: App Store 配置。
    返回:
        lookup `results` 中的字典列表；结构异常/失败抛 FetchError。
    """
    if not track_ids:
        return []
    ids = ",".join(str(int(track_id)) for track_id in track_ids)
    url = settings.lookup_url.format(country=settings.country, track_id=ids)
    data = await fetch_json(
        client,
        url,
        max_retries=settings.max_retries,
        backoff_base_seconds=settings.backoff_base_seconds,
        backoff_max_seconds=settings.backoff_max_seconds,
        headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
    )
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise FetchError(f"itunes lookup 返回结构异常: track_ids={ids}")
    return [item for item in results if isinstance(item, dict)]
