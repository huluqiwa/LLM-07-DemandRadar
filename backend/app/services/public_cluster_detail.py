"""需求卡页（DR-033）公开只读服务。

边界：
- 头部字段来自最新已发布版本快照；证据成员来自 `cluster_evidence` 实时关联。
- 只返回 `summary_60`，不读取/返回 `evidence.body`。
- 详情响应走单层 Redis 300s 缓存，故障/超时/坏数据降级直查数据库；证据列表不缓存。
- 草稿、归档、缺快照或不存在统一抛 `ClusterNotFoundError`，由路由转 404。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.api_config import ApiConfig, get_api_config
from app.cluster_angles import (
    ClusterAnglesConfig,
    get_cluster_angles_config,
    resolve_theme_angles,
)
from app.pipeline.metrics import assign_gap_grade
from app.pipeline.metrics_config import MetricsConfig, get_metrics_config
from app.repositories.clusters import get_latest_review_date
from app.repositories.public_cluster_detail import (
    ClusterEvidenceRow,
    PublishedClusterSnapshotRow,
    count_cluster_evidence,
    get_cluster_rating_counts,
    get_published_cluster_snapshot,
    get_taxonomy_names,
    list_cluster_evidence_page,
    list_cluster_member_product_ids,
)
from app.repositories.public_products import PeerProductRow, list_category_peer_rows
from app.schemas.public import (
    ClusterDetailHeader,
    ClusterDetailResponse,
    ClusterEvidenceGroup,
    ClusterEvidenceItem,
    ClusterEvidenceResponse,
    ClusterReferenceProduct,
)
from app.services.public_clusters import CacheClient, get_redis_client
from app.services.public_profile import compute_coverage_days

logger = logging.getLogger(__name__)

_DEFAULT_REDIS = object()
_GENERIC_RANT_CODE = "generic_rant"
_MISSING_THEME_LABEL = "近 30 日无该主题负面记录"
_SIGNAL_LABELS: dict[str, str] = {"A": "强信号", "B": "中信号", "C": "弱信号"}
_TREND_LABELS: dict[str, str] = {"up": "上升", "down": "下降", "flat": "持平"}


class ClusterNotFoundError(Exception):
    """公开需求卡接口目标不可见（草稿/归档/缺快照/不存在）时抛出。"""


@dataclass(frozen=True, slots=True)
class ClusterDetailBundle:
    """需求卡详情的内部加载结果：公开响应 + 已查过的快照/成员/同品类行。"""

    response: ClusterDetailResponse
    snapshot_row: PublishedClusterSnapshotRow
    member_product_ids: set[int]
    peers: list[PeerProductRow]


def map_signal_label(level: str | None) -> str | None:
    """把信号强度档位映射为中文标签；未知值返回 None。"""
    if level is None:
        return None
    return _SIGNAL_LABELS.get(level)


def map_trend_label(trend: str | None) -> str | None:
    """把趋势枚举映射为中文标签；未知值返回 None。"""
    if trend is None:
        return None
    return _TREND_LABELS.get(trend)


def _to_float(value: Any) -> float | None:
    """把快照 JSONB 中的数值安全转为 float（None/坏值返回 None）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any, default: int = 0) -> int:
    """把快照 JSONB 中的数值安全转为 int（None/坏值返回 default）。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _optional_text(value: Any) -> str | None:
    """空字符串/纯空白统一视为 None，其余去首尾空白后保留。"""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _to_date(value: Any) -> date | None:
    """把快照 JSONB 中的日期安全解析为 date（坏值返回 None）。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _signal_level(value: Any) -> Literal["A", "B", "C"] | None:
    """仅接受 A/B/C 三档，其余归为 None。"""
    if value in ("A", "B", "C"):
        return cast(Literal["A", "B", "C"], value)
    return None


def _trend(value: Any) -> Literal["up", "down", "flat"] | None:
    """仅接受 up/down/flat 三值，其余归为 None。"""
    if value in ("up", "down", "flat"):
        return cast(Literal["up", "down", "flat"], value)
    return None


def _snapshot_id(snapshot: dict[str, Any], key: str, fallback: int | None) -> int | None:
    """快照含该键时以快照为准（null 即 None），缺键才回退簇当前值。"""
    if key in snapshot:
        value = snapshot[key]
        if value is None:
            return None
        parsed = _to_int(value, 0)
        return parsed if parsed > 0 else fallback
    return fallback


def snapshot_evidence_ids(snapshot: dict[str, Any]) -> list[int] | None:
    """取快照冻结的成员证据 ID；旧快照缺键/非法返回 None（回退实时 cluster_evidence）。"""
    if "evidence_ids" not in snapshot:
        return None
    raw = snapshot.get("evidence_ids")
    if not isinstance(raw, list):
        return None
    ids: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            return None
        ids.append(item)
    return sorted(set(ids))


def _find_theme_entry(
    raw_themes: Any, *, theme_id: int, theme_code: str | None
) -> dict[str, Any] | None:
    """在产品快照主题列表里按主题编号（缺省按编码）匹配条目。"""
    if not isinstance(raw_themes, list):
        return None
    fallback: dict[str, Any] | None = None
    for raw in raw_themes:
        if not isinstance(raw, dict):
            continue
        if _to_int(raw.get("theme_id"), 0) == theme_id:
            return raw
        if theme_code and raw.get("theme_code") == theme_code and fallback is None:
            fallback = raw
    return fallback


def build_reference_products(
    peers: list[PeerProductRow],
    *,
    member_product_ids: set[int],
    theme_id: int | None,
    theme_code: str | None,
    theme_name: str,
    cluster_gap_score: float | None,
    window_days: int,
    limit: int,
) -> list[ClusterReferenceProduct]:
    """筛选同品类同主题低缺口参照候选并排序。

    条件：启用中、非本簇成员、覆盖天数达到窗口且快照样本充足、同主题缺口分低于本簇。
    同主题条目缺失按“近 30 日无该主题负面”处理（gap_score=None，排序在最前）。
    """
    if (
        theme_id is None
        or theme_code == _GENERIC_RANT_CODE
        or cluster_gap_score is None
        or limit <= 0
    ):
        return []
    candidates: list[ClusterReferenceProduct] = []
    for peer in peers:
        if not peer.is_active or peer.id in member_product_ids:
            continue
        metrics = peer.metrics
        if not isinstance(metrics, dict):
            continue
        if not bool(metrics.get("sample_sufficient", False)):
            continue
        coverage_days = compute_coverage_days(peer.coverage_start, peer.coverage_end)
        if coverage_days < window_days:
            continue
        entry = _find_theme_entry(metrics.get("themes"), theme_id=theme_id, theme_code=theme_code)
        if entry is None:
            gap_score: float | None = None
            theme_share: float | None = None
            gap_label: str | None = _MISSING_THEME_LABEL
        else:
            gap_score = _to_float(entry.get("gap_score"))
            theme_share = _to_float(entry.get("theme_share"))
            gap_label = None
            if gap_score is not None and gap_score >= cluster_gap_score:
                continue
        candidates.append(
            ClusterReferenceProduct(
                product_id=peer.id,
                name=peer.name,
                theme_name=theme_name,
                gap_score=gap_score,
                theme_share=theme_share,
                gap_label=gap_label,
                coverage_start=peer.coverage_start,
                coverage_end=peer.coverage_end,
                coverage_days=coverage_days,
            )
        )

    candidates.sort(
        key=lambda item: (
            0 if item.gap_score is None else 1,
            item.gap_score if item.gap_score is not None else 0.0,
            item.product_id,
        )
    )
    return candidates[:limit]


def group_cluster_evidence(rows: list[ClusterEvidenceRow]) -> list[ClusterEvidenceGroup]:
    """把分页后的证据行按产品归组，保持查询给出的分组顺序与组内顺序。"""
    groups: dict[int, ClusterEvidenceGroup] = {}
    ordered: list[ClusterEvidenceGroup] = []
    for row in rows:
        group = groups.get(row.product_id)
        if group is None:
            group = ClusterEvidenceGroup(
                product_id=row.product_id,
                product_name=row.product_name,
                total_count=row.product_total,
                items=[],
            )
            groups[row.product_id] = group
            ordered.append(group)
        group.items.append(
            ClusterEvidenceItem(
                id=row.id,
                summary_60=row.summary_60,
                rating=row.rating,
                review_date=row.review_date,
                source_url=row.source_url,
            )
        )
    return ordered


def build_cluster_cache_key(cluster_id: int, config: ApiConfig) -> str:
    """需求卡详情缓存 key：按簇编号隔离，前缀可配置以便整体失效。"""
    return f"{config.cluster_cache_prefix}:{cluster_id}"


def _resolve_cache_client(redis_client: CacheClient | None | object) -> CacheClient | None:
    """区分“未传（用默认客户端）”与“显式传 None（不用缓存）”。"""
    if redis_client is _DEFAULT_REDIS:
        return get_redis_client()
    return cast(CacheClient | None, redis_client)


async def fetch_public_cluster_detail_bundle(
    session: AsyncSession,
    *,
    cluster_id: int,
    config: ApiConfig | None = None,
    metrics_config: MetricsConfig | None = None,
    angles_config: ClusterAnglesConfig | None = None,
) -> ClusterDetailBundle:
    """直查数据库组装需求卡详情，并返回已查过的快照/成员/同品类行（供简报复用）。"""
    cfg = config or get_api_config()
    mcfg = metrics_config or get_metrics_config()
    angles_cfg = angles_config or get_cluster_angles_config()

    row = await get_published_cluster_snapshot(session, cluster_id)
    if row is None:
        raise ClusterNotFoundError(f"cluster {cluster_id} not visible")
    snapshot = row.snapshot

    category_id = _snapshot_id(snapshot, "category_id", row.cluster_category_id)
    theme_id = _snapshot_id(snapshot, "theme_id", row.cluster_theme_id)
    names = await get_taxonomy_names(session, category_id=category_id, theme_id=theme_id)

    title = _optional_text(snapshot.get("title")) or row.cluster_title
    one_liner = _optional_text(
        snapshot["one_liner"] if "one_liner" in snapshot else row.cluster_one_liner
    )
    counter_evidence = _optional_text(
        snapshot["counter_evidence"]
        if "counter_evidence" in snapshot
        else row.cluster_counter_evidence
    )
    gap_score = _to_float(snapshot.get("gap_score"))
    signal_level = _signal_level(snapshot.get("signal_level"))
    trend = _trend(snapshot.get("trend"))
    evidence_count = _to_int(snapshot.get("evidence_count"), 0)
    product_count = _to_int(snapshot.get("product_count"), 0)
    coverage_start = _to_date(snapshot.get("coverage_start"))
    coverage_end = _to_date(snapshot.get("coverage_end"))

    header = ClusterDetailHeader(
        id=row.cluster_id,
        title=title,
        one_liner=one_liner,
        category_code=names.category_code,
        category_name=names.category_name,
        theme_code=names.theme_code,
        theme_name=names.theme_name,
        gap_score=gap_score,
        gap_grade=assign_gap_grade(gap_score, mcfg.grade_thresholds),
        signal_level=signal_level,
        signal_label=map_signal_label(signal_level),
        trend=trend,
        trend_label=map_trend_label(trend),
        evidence_count=evidence_count,
        product_count=product_count,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        version=row.version,
    )

    snapshot_evidence = snapshot_evidence_ids(snapshot)
    member_ids = await list_cluster_member_product_ids(
        session, row.cluster_id, evidence_ids=snapshot_evidence
    )
    peers: list[PeerProductRow] = []
    if (
        category_id is not None
        and theme_id is not None
        and names.theme_code != _GENERIC_RANT_CODE
        and gap_score is not None
    ):
        peers = await list_category_peer_rows(session, category_id)
    reference_products = build_reference_products(
        peers,
        member_product_ids=member_ids,
        theme_id=theme_id,
        theme_code=names.theme_code,
        theme_name=names.theme_name or "",
        cluster_gap_score=gap_score,
        window_days=mcfg.window_days,
        limit=cfg.cluster_reference_count,
    )
    data_cutoff = await get_latest_review_date(session)
    angles = resolve_theme_angles(names.theme_code, angles_cfg)
    return ClusterDetailBundle(
        response=ClusterDetailResponse(
            cluster=header,
            counter_evidence=counter_evidence,
            angles=angles,
            reference_products=reference_products,
            data_cutoff=data_cutoff,
        ),
        snapshot_row=row,
        member_product_ids=member_ids,
        peers=peers,
    )


async def fetch_public_cluster_detail(
    session: AsyncSession,
    *,
    cluster_id: int,
    config: ApiConfig | None = None,
    metrics_config: MetricsConfig | None = None,
    angles_config: ClusterAnglesConfig | None = None,
) -> ClusterDetailResponse:
    """直查数据库组装需求卡详情（不含缓存逻辑；兼容原调用方）。"""
    bundle = await fetch_public_cluster_detail_bundle(
        session,
        cluster_id=cluster_id,
        config=config,
        metrics_config=metrics_config,
        angles_config=angles_config,
    )
    return bundle.response


async def get_public_cluster_detail(
    session: AsyncSession,
    *,
    cluster_id: int,
    redis_client: CacheClient | None | object = _DEFAULT_REDIS,
    config: ApiConfig | None = None,
    metrics_config: MetricsConfig | None = None,
    angles_config: ClusterAnglesConfig | None = None,
) -> ClusterDetailResponse:
    """带单层 Redis 缓存的公开需求卡详情；缓存故障降级直查数据库。"""
    cfg = config or get_api_config()
    client = _resolve_cache_client(redis_client)
    cache_key = build_cluster_cache_key(cluster_id, cfg)

    if client is not None:
        try:
            cached = await asyncio.wait_for(
                client.get(cache_key), timeout=cfg.redis_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - 缓存任何故障都必须降级
            logger.warning("public cluster cache read failed: %s", type(exc).__name__)
        else:
            if cached:
                try:
                    return ClusterDetailResponse.model_validate_json(cached)
                except ValueError:
                    logger.warning("public cluster cached payload invalid, refetching")

    detail = await fetch_public_cluster_detail(
        session,
        cluster_id=cluster_id,
        config=cfg,
        metrics_config=metrics_config,
        angles_config=angles_config,
    )

    if client is not None:
        try:
            await asyncio.wait_for(
                client.setex(cache_key, cfg.cluster_cache_ttl_seconds, detail.model_dump_json()),
                timeout=cfg.redis_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - 缓存写失败不影响本次返回
            logger.warning("public cluster cache write failed: %s", type(exc).__name__)

    return detail


async def get_public_cluster_evidence(
    session: AsyncSession,
    *,
    cluster_id: int,
    rating: int | None,
    page: int,
    size: int | None = None,
    config: ApiConfig | None = None,
) -> ClusterEvidenceResponse:
    """需求卡证据链：先确认簇公开可见，再按产品分组返回分页证据与星级计数。"""
    cfg = config or get_api_config()
    snapshot_row = await get_published_cluster_snapshot(session, cluster_id)
    if snapshot_row is None:
        raise ClusterNotFoundError(f"cluster {cluster_id} not visible")
    snapshot_evidence = snapshot_evidence_ids(snapshot_row.snapshot)
    page_size = cfg.cluster_evidence_page_size if size is None else size
    total = await count_cluster_evidence(
        session, cluster_id=cluster_id, rating=rating, evidence_ids=snapshot_evidence
    )
    offset = (page - 1) * page_size
    rows: list[ClusterEvidenceRow] = []
    if total > 0 and offset < total:
        rows = await list_cluster_evidence_page(
            session,
            cluster_id=cluster_id,
            rating=rating,
            limit=page_size,
            offset=offset,
            evidence_ids=snapshot_evidence,
        )
    total_pages = (total + page_size - 1) // page_size if total else 0
    rating_counts = await get_cluster_rating_counts(
        session, cluster_id, evidence_ids=snapshot_evidence
    )
    data_cutoff = await get_latest_review_date(session)
    return ClusterEvidenceResponse(
        cluster_id=cluster_id,
        groups=group_cluster_evidence(rows),
        page=page,
        size=page_size,
        total=total,
        total_pages=total_pages,
        rating_counts=rating_counts,
        data_cutoff=data_cutoff,
    )
