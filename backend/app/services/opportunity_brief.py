"""DR-052 机会简报：把已发布簇组织成 PM 可带进评审的决策页。

边界：
- 只读已发布簇的最新 `cluster_version` 快照、冻结成员证据与竞品快照；
- `why_now` 另按同品类同主题、在架产品统计公开 evidence 的聚合计数（不返回摘要/正文）；
- 所有判定/置信度由确定性规则和配置计算，不调用 LLM；
- 只返回 `summary_60`，绝不读取或返回 `evidence.body`；
- 草稿/归档/缺快照统一抛 `ClusterNotFoundError`，由路由转 404。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.api_config import ApiConfig, get_api_config
from app.opportunity_config import OpportunityConfig, get_opportunity_config
from app.repositories.public_cluster_detail import (
    TopEvidenceRow,
    count_cluster_evidence_between,
    count_recent_theme_evidence,
    get_category_coverage,
    list_cluster_evidence_ids,
    list_cluster_top_evidence,
)
from app.repositories.public_products import PeerProductRow
from app.schemas.opportunity import (
    ConfidenceCode,
    OpportunityAlternativeItem,
    OpportunityAlternatives,
    OpportunityAudience,
    OpportunityBriefResponse,
    OpportunityCompetitorItem,
    OpportunityCompetitors,
    OpportunityEvidenceItem,
    OpportunityMethodology,
    OpportunityRisks,
    OpportunityStructuredTagItem,
    OpportunityStructuredTags,
    OpportunitySummary,
    OpportunityValidation,
    OpportunityVerdict,
    OpportunityWedge,
    OpportunityWhyNow,
)
from app.services.evidence_tags import get_approved_tag_summary
from app.services.public_cluster_detail import (
    fetch_public_cluster_detail_bundle,
    snapshot_evidence_ids,
)
from app.services.public_clusters import CacheClient, get_redis_client
from app.services.public_profile import normalize_themes

logger = logging.getLogger(__name__)

_DEFAULT_REDIS = object()
_VERDICT_LABELS: dict[str, str] = {
    "priority_validate": "优先验证",
    "observe": "持续观察",
    "hold": "暂不投入",
}
_CONFIDENCE_LABELS: dict[str, str] = {"high": "高", "medium": "中", "low": "低"}
_TREND_LABELS: dict[str, str] = {"up": "上升", "flat": "持平", "down": "下降"}


class OpportunityDisabledError(Exception):
    """机会简报被配置关闭。"""


@dataclass(frozen=True, slots=True)
class OpportunityMetrics:
    """判定与置信度所需的确定性输入。"""

    gap_score: float | None
    signal_level: str | None
    trend: str | None
    evidence_count: int
    product_count: int
    coverage_days: int
    has_audience_tags: bool
    has_scene_tags: bool
    competitor_count: int


@dataclass(frozen=True, slots=True)
class VerdictResult:
    """判定结果：code/置信度/理由/数据缺口。"""

    code: str
    confidence: ConfidenceCode
    reasons: list[str]
    data_gaps: list[str]


def _safe_int(value: Any, default: int = 0) -> int:
    """把快照 JSONB 中的数值安全转为 int。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _snapshot_id(snapshot: dict[str, Any], key: str, fallback: int | None) -> int | None:
    """快照含该键时以快照为准（显式 null 即 None），缺键才回退簇当前值。"""
    if key not in snapshot:
        return fallback
    value = snapshot[key]
    if value is None:
        return None
    parsed = _safe_int(value, 0)
    return parsed if parsed > 0 else fallback


def _coverage_days(start: date | None, end: date | None) -> int:
    """覆盖天数按含首尾自然日计算；缺任一端返回 0。"""
    if start is None or end is None:
        return 0
    return max(0, (end - start).days + 1)


def _string_list(value: Any) -> list[str]:
    """只接受 JSON 字符串数组；非数组/混合类型安全忽略，避免把字符串按字符拆开。"""
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _parse_datetime(value: Any) -> datetime | None:
    """解析快照里的 ISO 时间；坏值返回 None。"""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _audience_note(audience_tags: list[str], scene_tags: list[str]) -> str:
    """人群/场景标签的来源与缺口说明，避免部分缺失时说成全部缺失。"""
    if not audience_tags and not scene_tags:
        return "运营尚未标注人群/场景"
    if not audience_tags:
        return "人群标签缺失；场景标签来自运营维护"
    if not scene_tags:
        return "场景标签缺失；人群标签来自运营维护"
    return "来自运营维护的人群/场景标签"


def _trend_copy(
    trend: str | None,
    recent_count: int,
    recent_days: int,
    scope: Literal["category_theme", "snapshot_members"],
) -> str:
    """生成“为什么现在”的确定性说明，不编造趋势或采集状态。"""
    prefix = {
        "up": "趋势上升",
        "flat": "趋势持平",
        "down": "趋势下降",
        None: "趋势样本不足",
    }.get(trend, "趋势样本不足")
    scope_label = "同品类同主题在架产品" if scope == "category_theme" else "同批产品"
    return f"{prefix}；最近 {recent_days} 天新增 {recent_count} 条{scope_label}公开证据。"


def _coverage_note(
    *,
    stale: bool,
    short: bool,
    start: date | None,
    end: date | None,
    scope: Literal["category_theme", "snapshot_members"],
) -> str:
    """覆盖区间不足/停滞时的明确提示，避免把 0 条误读成最近没有新证据。"""
    label = "同品类" if scope == "category_theme" else "本簇"
    if stale:
        return f" {label}数据止于 {end.isoformat() if end else '未知'}，最近窗口不能代表当前市场。"
    if short:
        return (
            f" {label}覆盖 {start.isoformat() if start else '未知'} 至 "
            f"{end.isoformat() if end else '未知'}，样本区间不足。"
        )
    return ""


def evaluate_verdict(metrics: OpportunityMetrics, config: OpportunityConfig) -> VerdictResult:
    """按配置阈值计算判定、置信度、理由与数据缺口（纯函数）。"""
    reasons: list[str] = []
    if metrics.gap_score is None:
        reasons.append("缺口分缺失")
    else:
        reasons.append(f"缺口分 {metrics.gap_score:.2f}，阈值 {config.priority_min_gap:.0f}")
    reasons.append(f"证据 {metrics.evidence_count} 条、覆盖 {metrics.product_count} 款产品")
    if metrics.trend is None:
        reasons.append("趋势样本不足，暂不能判断加速或减速")
    else:
        reasons.append(f"趋势为{_TREND_LABELS.get(metrics.trend, '未知')}")

    data_gaps: list[str] = []
    if not metrics.has_audience_tags and not metrics.has_scene_tags:
        data_gaps.append("运营尚未标注人群/场景")
    elif not metrics.has_audience_tags:
        data_gaps.append("运营尚未标注人群")
    elif not metrics.has_scene_tags:
        data_gaps.append("运营尚未标注场景")
    if metrics.trend is None:
        data_gaps.append("趋势样本不足")
    if metrics.coverage_days < config.coverage_gap_min_days:
        data_gaps.append(f"覆盖天数不足 {config.coverage_gap_min_days} 天")
    if metrics.competitor_count == 0:
        data_gaps.append("暂无可比竞品快照")
    if metrics.evidence_count == 0:
        data_gaps.append("暂无公开证据")

    if (
        metrics.evidence_count < config.hold_max_evidence
        or metrics.product_count < config.hold_max_products
        or metrics.coverage_days < config.hold_max_coverage_days
    ):
        code = "hold"
    elif (
        metrics.gap_score is not None
        and metrics.gap_score >= config.priority_min_gap
        and metrics.evidence_count >= config.priority_min_evidence
        and metrics.product_count >= config.priority_min_products
        and metrics.coverage_days >= config.priority_min_coverage_days
        and metrics.signal_level in ("A", "B")
        and metrics.trend != "down"
    ):
        code = "priority_validate"
    else:
        code = "observe"

    has_key_gap = (
        not metrics.has_audience_tags or not metrics.has_scene_tags or metrics.trend is None
    )
    if has_key_gap:
        confidence: ConfidenceCode = "low"
    elif (
        metrics.evidence_count >= config.confidence_high_min_evidence
        and metrics.product_count >= config.confidence_high_min_products
        and metrics.coverage_days >= config.confidence_high_min_coverage_days
        and metrics.signal_level == "A"
    ):
        confidence = "high"
    elif (
        metrics.evidence_count >= config.confidence_medium_min_evidence
        and metrics.product_count >= config.confidence_medium_min_products
        and metrics.coverage_days >= config.confidence_medium_min_coverage_days
    ):
        confidence = "medium"
    else:
        confidence = "low"

    return VerdictResult(
        code=code,
        confidence=confidence,
        reasons=reasons[:3],
        data_gaps=data_gaps,
    )


def _competitor_items(
    peers: list[PeerProductRow],
    *,
    member_ids: set[int],
    theme_id: int | None,
    limit: int,
) -> list[OpportunityCompetitorItem]:
    """从簇成员产品快照里取该主题的占比与缺口（确定性 SQL 结果）。"""
    if theme_id is None:
        return []
    items: list[OpportunityCompetitorItem] = []
    for peer in peers:
        if peer.id not in member_ids or peer.metrics is None or not peer.is_active:
            continue
        if not bool(peer.metrics.get("sample_sufficient", False)):
            continue
        negative_count = _safe_int(peer.metrics.get("negative_count_30d"), 0)
        themes = normalize_themes(peer.metrics, negative_count)
        target = next(
            (theme for theme in themes if theme.theme_id == theme_id and not theme.is_unclassified),
            None,
        )
        if target is None:
            continue
        items.append(
            OpportunityCompetitorItem(
                product_id=peer.id,
                name=peer.name,
                theme_share=target.share,
                gap_score=target.gap_score,
                gap_label=target.gap_grade,
            )
        )
    items.sort(
        key=lambda item: (
            -(item.gap_score if item.gap_score is not None else -1.0),
            -(item.theme_share or 0.0),
            item.product_id,
        )
    )
    return items[:limit]


def _evidence_item(row: TopEvidenceRow) -> OpportunityEvidenceItem:
    """把需求卡证据行映射为公开摘要条目（不含正文）。"""
    return OpportunityEvidenceItem(
        id=row.id,
        product_id=row.product_id,
        product_name=row.product_name,
        rating=row.rating,
        review_date=row.review_date,
        summary_60=row.summary_60,
        source_url=row.source_url,
    )


def build_opportunity_cache_key(cluster_id: int, config: ApiConfig) -> str:
    """机会简报缓存 key；复用需求卡前缀，发布失效时一起清掉。"""
    return f"{config.cluster_cache_prefix}:brief:{cluster_id}"


def _resolve_cache_client(redis_client: CacheClient | None | object) -> CacheClient | None:
    """区分“未传（用默认客户端）”与“显式传 None（不用缓存）”。"""
    if redis_client is _DEFAULT_REDIS:
        return get_redis_client()
    return cast(CacheClient | None, redis_client)


async def fetch_opportunity_brief(
    session: AsyncSession,
    *,
    cluster_id: int,
    config: OpportunityConfig | None = None,
    api_config: ApiConfig | None = None,
) -> OpportunityBriefResponse:
    """直查数据库组装机会简报（不含缓存逻辑）。"""
    cfg = config or get_opportunity_config()
    api_cfg = api_config or get_api_config()
    bundle = await fetch_public_cluster_detail_bundle(
        session,
        cluster_id=cluster_id,
        config=api_cfg,
    )
    detail = bundle.response
    snapshot_row = bundle.snapshot_row
    snapshot = snapshot_row.snapshot

    category_id = _snapshot_id(snapshot, "category_id", snapshot_row.cluster_category_id)
    theme_id = _snapshot_id(snapshot, "theme_id", snapshot_row.cluster_theme_id)
    evidence_ids = snapshot_evidence_ids(snapshot)
    audience_tags = _string_list(snapshot.get("audience_tags"))
    scene_tags = _string_list(snapshot.get("scene_tags"))
    counter_evidence = detail.counter_evidence
    member_ids = bundle.member_product_ids
    peers = bundle.peers
    competitor_items = _competitor_items(
        peers,
        member_ids=member_ids,
        theme_id=theme_id,
        limit=cfg.competitor_limit,
    )

    coverage_days = _coverage_days(detail.cluster.coverage_start, detail.cluster.coverage_end)
    recent_until = detail.data_cutoff or detail.cluster.coverage_end
    recent_count = 0
    recent_scope: Literal["category_theme", "snapshot_members"] = "snapshot_members"
    recent_start: date | None = None
    if recent_until is not None:
        recent_start = recent_until - timedelta(days=cfg.recent_days - 1)
        if category_id is not None and theme_id is not None:
            recent_scope = "category_theme"
            recent_count = await count_recent_theme_evidence(
                session,
                category_id=category_id,
                theme_id=theme_id,
                start=recent_start,
                end=recent_until,
            )
        else:
            recent_count = await count_cluster_evidence_between(
                session,
                cluster_id=cluster_id,
                evidence_ids=evidence_ids,
                start=recent_start,
                end=recent_until,
            )

    coverage_start = detail.cluster.coverage_start
    coverage_end = detail.cluster.coverage_end
    if recent_scope == "category_theme" and category_id is not None:
        category_coverage = await get_category_coverage(session, category_id=category_id)
        coverage_start = category_coverage.coverage_start or coverage_start
        coverage_end = category_coverage.coverage_end or coverage_end
    coverage_stale = bool(
        coverage_end is not None and recent_start is not None and coverage_end < recent_start
    )
    coverage_short = bool(
        not coverage_stale
        and recent_start is not None
        and recent_until is not None
        and (
            coverage_start is None
            or coverage_end is None
            or coverage_start > recent_start
            or coverage_end < recent_until
        )
    )
    metrics = OpportunityMetrics(
        gap_score=detail.cluster.gap_score,
        signal_level=detail.cluster.signal_level,
        trend=detail.cluster.trend,
        evidence_count=detail.cluster.evidence_count,
        product_count=detail.cluster.product_count,
        coverage_days=coverage_days,
        has_audience_tags=bool(audience_tags),
        has_scene_tags=bool(scene_tags),
        competitor_count=len(competitor_items),
    )
    verdict = evaluate_verdict(metrics, cfg)

    evidence_rows = await list_cluster_top_evidence(
        session,
        cluster_id=cluster_id,
        evidence_ids=evidence_ids,
        limit=cfg.evidence_limit,
    )
    alternatives = [
        OpportunityAlternativeItem(
            product_id=item.product_id,
            name=item.name,
            gap_score=item.gap_score,
            theme_share=item.theme_share,
            gap_label=item.gap_label,
        )
        for item in detail.reference_products[: cfg.alternative_limit]
    ]
    tag_evidence_ids = (
        evidence_ids
        if evidence_ids is not None
        else await list_cluster_evidence_ids(session, cluster_id)
    )
    return OpportunityBriefResponse(
        cluster_id=cluster_id,
        version=detail.cluster.version,
        generated_at=datetime.now(UTC),
        data_cutoff=detail.data_cutoff,
        verdict=OpportunityVerdict(
            code=cast(Literal["priority_validate", "observe", "hold"], verdict.code),
            label=_VERDICT_LABELS[verdict.code],
            confidence=verdict.confidence,
            confidence_label=_CONFIDENCE_LABELS[verdict.confidence],
            note=cfg.verdict_notes[verdict.code],
            reasons=verdict.reasons,
            data_gaps=verdict.data_gaps,
        ),
        summary=OpportunitySummary(
            title=detail.cluster.title,
            one_liner=detail.cluster.one_liner,
            category_code=detail.cluster.category_code,
            category_name=detail.cluster.category_name,
            theme_code=detail.cluster.theme_code,
            theme_name=detail.cluster.theme_name,
            evidence_count=detail.cluster.evidence_count,
            product_count=detail.cluster.product_count,
            coverage_start=detail.cluster.coverage_start,
            coverage_end=detail.cluster.coverage_end,
            gap_score=detail.cluster.gap_score,
            gap_grade=detail.cluster.gap_grade,
            signal_level=detail.cluster.signal_level,
            signal_label=detail.cluster.signal_label,
            trend=detail.cluster.trend,
            trend_label=detail.cluster.trend_label,
            version=detail.cluster.version,
        ),
        why_now=OpportunityWhyNow(
            trend=detail.cluster.trend,
            recent_evidence_count=recent_count,
            recent_days=cfg.recent_days,
            recent_scope=recent_scope,
            coverage_start=coverage_start,
            coverage_end=coverage_end,
            coverage_stale=coverage_stale,
            coverage_short=coverage_short,
            published_at=_parse_datetime(snapshot.get("published_at")),
            note=_trend_copy(detail.cluster.trend, recent_count, cfg.recent_days, recent_scope)
            + _coverage_note(
                stale=coverage_stale,
                short=coverage_short,
                start=coverage_start,
                end=coverage_end,
                scope=recent_scope,
            ),
        ),
        audience=OpportunityAudience(
            audience_tags=audience_tags,
            scene_tags=scene_tags,
            note=_audience_note(audience_tags, scene_tags),
        ),
        alternatives=OpportunityAlternatives(
            items=alternatives,
            note="同品类同主题缺口推断，不是真实用户迁移数据",
        ),
        competitor_gap=OpportunityCompetitors(
            items=competitor_items,
            note="来自最近一次产品快照；仅列在架且样本充足的成员产品",
        ),
        wedge=OpportunityWedge(
            items=detail.angles,
            note="主题级配置模板，不是结论",
        ),
        risks=OpportunityRisks(
            counter_evidence=counter_evidence,
            items=[
                *cfg.static_risks,
                *(["存在反证记录，需在验证阶段确认边界"] if counter_evidence is not None else []),
            ],
        ),
        validation=OpportunityValidation(
            items=list(cfg.validation_templates[verdict.code]),
            note="验证动作模板，需结合团队资源裁剪",
        ),
        evidence=[_evidence_item(row) for row in evidence_rows],
        structured_tags=OpportunityStructuredTags(
            items=[
                OpportunityStructuredTagItem(
                    tag_type=item.tag_type,
                    label=item.label,
                    value=item.value,
                    evidence_count=item.evidence_count,
                    evidence_ids=item.evidence_ids,
                )
                for item in await get_approved_tag_summary(session, evidence_ids=tag_evidence_ids)
            ],
            note="来自已审核证据标签；未审核/已拒绝不展示",
        ),
        methodology=OpportunityMethodology(
            gap_score_note=cfg.methodology_gap_note,
            sample_note=cfg.methodology_sample_note,
            version="brief-v1",
        ),
    )


async def get_opportunity_brief(
    session: AsyncSession,
    *,
    cluster_id: int,
    redis_client: CacheClient | None | object = _DEFAULT_REDIS,
    config: OpportunityConfig | None = None,
    api_config: ApiConfig | None = None,
) -> OpportunityBriefResponse:
    """带 Redis 单层缓存的机会简报；缓存任何故障都降级直查数据库。"""
    cfg = config or get_opportunity_config()
    if not cfg.enabled:
        raise OpportunityDisabledError()
    api_cfg = api_config or get_api_config()
    client = _resolve_cache_client(redis_client)
    cache_key = build_opportunity_cache_key(cluster_id, api_cfg)

    if client is not None:
        try:
            cached = await asyncio.wait_for(
                client.get(cache_key), timeout=api_cfg.redis_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - 缓存故障必须降级
            logger.warning("opportunity cache read failed: %s", type(exc).__name__)
        else:
            if cached:
                try:
                    return OpportunityBriefResponse.model_validate_json(cached)
                except ValueError:
                    logger.warning("opportunity cached payload invalid, refetching")

    brief = await fetch_opportunity_brief(
        session,
        cluster_id=cluster_id,
        config=cfg,
        api_config=api_cfg,
    )
    if client is not None:
        try:
            await asyncio.wait_for(
                client.setex(cache_key, cfg.cache_ttl_seconds, brief.model_dump_json()),
                timeout=api_cfg.redis_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - 写缓存失败不影响本次返回
            logger.warning("opportunity cache write failed: %s", type(exc).__name__)
    return brief
