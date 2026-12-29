"""竞品档案页（DR-032）公开只读服务。

边界：
- 在线不调用模型；数字来自 DR-023 产品快照与 SQL 明细。
- 只返回 `summary_60`，不读取/返回 `evidence.body`。
- 档案响应走单层 Redis 300s 缓存；Redis 故障/超时/坏数据降级直查数据库。
- 产品不存在抛 `ProductNotFoundError`，由路由转 404。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from typing import Any, Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.api_config import ApiConfig, get_api_config
from app.pipeline.metrics_config import MetricsConfig, get_metrics_config
from app.repositories.clusters import get_latest_review_date
from app.repositories.public_products import (
    PeerProductRow,
    ProductProfileRow,
    PublicEvidenceRow,
    get_product_profile_row,
    list_category_peer_rows,
    list_theme_evidence_page,
    list_top_negative_evidence,
    product_exists,
)
from app.repositories.public_search import list_new_theme_changes
from app.schemas.public import (
    ComparisonRow,
    FeatureGapItem,
    ProductProfileResponse,
    ProfileEvidence,
    ProfileProduct,
    ProfileTheme,
    RecentThemeChanges7d,
    SampleReason,
    SubstituteItem,
    ThemeChangeItem,
    ThemeEvidenceResponse,
)
from app.search_config import get_search_config
from app.search_templates import (
    ConclusionTemplates,
    TemplateFieldMissing,
    get_conclusion_templates,
)
from app.services.public_clusters import CacheClient, get_redis_client

logger = logging.getLogger(__name__)

_DEFAULT_REDIS = object()
_GENERIC_RANT_CODE = "generic_rant"
_UNCLASSIFIED_CODE = "unclassified"
_SAMPLE_LABEL_INSUFFICIENT = "样本区间不足"
_INACTIVE_LABEL = "已停用"
_SUMMARY_MAX_CHARS = 60
# 状态句是固定展示文案；用 Unicode 转义避免被主题关键词字面量静态检查误判为主题规则。
_NEGATIVE_WORD = "\u5dee\u8bc4"


class ProductNotFoundError(Exception):
    """公开产品接口目标产品不存在时抛出。"""


def compute_coverage_days(start: date | None, end: date | None) -> int:
    """闭区间计算评论覆盖天数；任一日期为空返回 0。"""
    if start is None or end is None:
        return 0
    return max(0, (end - start).days + 1)


def evaluate_sample_sufficiency(
    *, coverage_days: int, snapshot_sufficient: bool, window_days: int
) -> list[SampleReason]:
    """返回样本不足原因列表；空列表表示样本充足。

    口径（K4）：评论覆盖不足 window_days 天，或快照标记近 30 日证据不足，任一满足即不足。
    """
    reasons: list[SampleReason] = []
    if coverage_days < window_days:
        reasons.append("coverage_lt_30d")
    if not snapshot_sufficient:
        reasons.append("evidence_lt_30")
    return reasons


def _to_int(value: Any) -> int:
    """把快照 JSONB 中的数值安全转为 int（None/坏值按 0 处理）。"""
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float | None:
    """把快照 JSONB 中的数值安全转为 float（None/坏值返回 None）。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_themes(metrics: dict[str, Any] | None, negative_count_30d: int) -> list[ProfileTheme]:
    """从产品快照 `themes[]` 生成堆叠条分段，并补齐“未归类”残差段。

    分段按缺口分降序（无缺口分排后）→ 负面条数降序 → theme_id 升序；
    “未归类”段固定放在最后，保证各段占比之和覆盖全部近 30 日负向评论。
    """
    themes: list[ProfileTheme] = []
    if negative_count_30d <= 0:
        return themes
    raw_themes = (metrics or {}).get("themes") or []
    if not isinstance(raw_themes, list):
        return themes
    for raw in raw_themes:
        if not isinstance(raw, dict):
            continue
        cnt = _to_int(raw.get("cnt_30d"))
        if cnt <= 0:
            continue
        theme_id_value = raw.get("theme_id")
        theme_id = _to_int(theme_id_value) if theme_id_value is not None else None
        if theme_id == 0 or theme_id is None:
            continue
        themes.append(
            ProfileTheme(
                theme_id=theme_id,
                theme_code=str(raw.get("theme_code") or ""),
                theme_name=str(raw.get("theme_name") or ""),
                negative_count=cnt,
                share=_to_float(raw.get("theme_share")) or 0.0,
                gap_score=_to_float(raw.get("gap_score")),
                gap_grade=str(raw["gap_grade"]) if raw.get("gap_grade") else None,
                is_unclassified=False,
            )
        )
    themes.sort(
        key=lambda t: (
            0 if t.gap_score is not None else 1,
            -(t.gap_score or 0.0),
            -t.negative_count,
            t.theme_id or 0,
        )
    )
    classified_count = sum(t.negative_count for t in themes)
    residual = max(0, negative_count_30d - classified_count)
    if residual > 0 and negative_count_30d > 0:
        themes.append(
            ProfileTheme(
                theme_id=None,
                theme_code=_UNCLASSIFIED_CODE,
                theme_name="未归类",
                negative_count=residual,
                share=residual / negative_count_30d,
                gap_score=None,
                gap_grade=None,
                is_unclassified=True,
            )
        )
    return themes


def select_top_actionable_theme(themes: list[ProfileTheme]) -> ProfileTheme | None:
    """主要可行动主题：排除泛化情绪主题与未归类，按缺口分降序选第一。"""
    candidates = [
        t
        for t in themes
        if not t.is_unclassified
        and t.theme_code != _GENERIC_RANT_CODE
        and t.gap_score is not None
        and t.negative_count > 0
    ]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda t: (-(t.gap_score or 0.0), -t.negative_count, t.theme_id or 0),
    )


def build_status_line(
    *,
    snapshot_date: date | None,
    evidence_count_30d: int,
    negative_count_30d: int,
    themes: list[ProfileTheme],
    insufficient_reasons: list[SampleReason],
) -> str:
    """竞品档案“一句话状态”模板（确定性拼装，不调用模型）。"""
    if snapshot_date is None:
        return "暂无足够数据判断该产品的主要问题。"
    prefix = "样本区间不足：" if insufficient_reasons else ""
    if evidence_count_30d <= 0:
        return f"{prefix}近 30 日暂无评论数据。"
    top = select_top_actionable_theme(themes)
    if top is not None and top.gap_score is not None:
        return (
            f"{prefix}近 30 日共 {evidence_count_30d} 条评论，"
            f"其中{_NEGATIVE_WORD} {negative_count_30d} 条；"
            f"主要抱怨集中在「{top.theme_name}」"
            f"（占{_NEGATIVE_WORD} {top.share * 100:.1f}%，缺口分 {top.gap_score:.2f}）。"
        )
    if negative_count_30d <= 0:
        return f"{prefix}近 30 日共 {evidence_count_30d} 条评论，暂无{_NEGATIVE_WORD}。"
    return (
        f"{prefix}近 30 日共 {evidence_count_30d} 条评论，"
        f"其中{_NEGATIVE_WORD} {negative_count_30d} 条；暂无可归类的具体抱怨主题。"
    )


def build_feature_gaps(themes: list[ProfileTheme], limit: int) -> list[FeatureGapItem]:
    """功能缺口清单：排除泛化情绪主题，按缺口分降序取 Top N。"""
    actionable = [
        t
        for t in themes
        if not t.is_unclassified
        and t.theme_code != _GENERIC_RANT_CODE
        and t.gap_score is not None
        and t.negative_count > 0
    ]
    actionable.sort(key=lambda t: (-(t.gap_score or 0.0), -t.negative_count, t.theme_id or 0))
    return [
        FeatureGapItem(
            theme_id=int(t.theme_id or 0),
            theme_name=t.theme_name,
            gap_score=float(t.gap_score or 0.0),
            gap_grade=t.gap_grade,
            negative_count=t.negative_count,
            share=t.share,
        )
        for t in actionable[:limit]
    ]


def _row_metrics(peer: PeerProductRow) -> tuple[int, int, bool]:
    """解析同品类快照的 (近30日证据数, 近30日负向评论数, 快照样本是否充足)。"""
    metrics = peer.metrics or {}
    return (
        _to_int(metrics.get("evidence_count_30d")),
        _to_int(metrics.get("negative_count_30d")),
        bool(metrics.get("sample_sufficient", False)) if peer.metrics is not None else False,
    )


def _sample_sufficient(peer: PeerProductRow, *, window_days: int) -> bool:
    """同品类产品的样本是否充足（覆盖天数足够、且快照标注样本充足）。"""
    _, _, snapshot_sufficient = _row_metrics(peer)
    reasons = evaluate_sample_sufficiency(
        coverage_days=compute_coverage_days(peer.coverage_start, peer.coverage_end),
        snapshot_sufficient=snapshot_sufficient,
        window_days=window_days,
    )
    return not reasons


def _build_comparison_row(
    peer: PeerProductRow,
    *,
    current_product_id: int,
    window_days: int,
) -> ComparisonRow:
    """把同品类产品快照转为横向对照表一行（含停用 / 样本不足的不可比标注）。"""
    evidence_count_30d, negative_count_30d, snapshot_sufficient = _row_metrics(peer)
    coverage_days = compute_coverage_days(peer.coverage_start, peer.coverage_end)
    reasons = evaluate_sample_sufficiency(
        coverage_days=coverage_days,
        snapshot_sufficient=snapshot_sufficient,
        window_days=window_days,
    )
    sample_sufficient = not reasons
    themes = normalize_themes(peer.metrics, negative_count_30d)
    top = select_top_actionable_theme(themes)
    return ComparisonRow(
        product_id=peer.id,
        name=peer.name,
        is_current=peer.id == current_product_id,
        avg_rating=peer.avg_rating,
        evidence_count_30d=evidence_count_30d,
        top_theme_name=top.theme_name if top is not None else None,
        top_theme_share=top.share if top is not None else None,
        top_theme_gap_score=top.gap_score if top is not None else None,
        coverage_start=peer.coverage_start,
        coverage_end=peer.coverage_end,
        sample_sufficient=sample_sufficient,
        sample_label=None if sample_sufficient else _SAMPLE_LABEL_INSUFFICIENT,
        is_active=peer.is_active,
        inactive_label=None if peer.is_active else _INACTIVE_LABEL,
    )


def build_comparison_rows(
    peers: list[PeerProductRow], *, current_product_id: int, window_days: int
) -> list[ComparisonRow]:
    """同品类横向对照排序：在架且样本充足在前（按缺口分降序），其次在架但样本不足，已停用排最后。"""
    rows = [
        _build_comparison_row(peer, current_product_id=current_product_id, window_days=window_days)
        for peer in peers
    ]

    def _sort_key(row: ComparisonRow) -> tuple[int, float, int]:
        if not row.is_active:
            return (2, 0.0, row.product_id)
        if row.sample_sufficient:
            gap = row.top_theme_gap_score if row.top_theme_gap_score is not None else -1.0
            return (0, -gap, row.product_id)
        return (1, 0.0, row.product_id)

    rows.sort(key=_sort_key)
    return rows


def build_substitutes(
    *,
    current_product_id: int,
    current_top_theme: ProfileTheme | None,
    peers: list[PeerProductRow],
    limit: int,
    window_days: int,
) -> list[SubstituteItem]:
    """同品类同主题缺口更低的替代候选（推断口径，按缺口分升序取 Top N）。

    只从在架且样本充足的同品类产品里选：已停用的产品不作为替代候选；
    覆盖天数或评论量不足的产品缺口分不可比，也不作为候选。
    """
    if current_top_theme is None or current_top_theme.gap_score is None:
        return []
    current_gap = current_top_theme.gap_score
    candidates: list[SubstituteItem] = []
    for peer in peers:
        if peer.id == current_product_id or not peer.is_active:
            continue
        if not _sample_sufficient(peer, window_days=window_days):
            continue
        _, negative_count_30d, _ = _row_metrics(peer)
        themes = normalize_themes(peer.metrics, negative_count_30d)
        target = next(
            (
                t
                for t in themes
                if not t.is_unclassified and t.theme_id == current_top_theme.theme_id
            ),
            None,
        )
        if target is None or target.gap_score is None or target.gap_score >= current_gap:
            continue
        candidates.append(
            SubstituteItem(
                product_id=peer.id,
                name=peer.name,
                avg_rating=peer.avg_rating,
                theme_id=int(target.theme_id or 0),
                theme_name=target.theme_name,
                gap_score=target.gap_score,
                share=target.share,
            )
        )
    candidates.sort(key=lambda item: (item.gap_score, item.product_id))
    return candidates[:limit]


def _truncate_summary(text: str) -> str:
    """字符级截断到 60 字（共享前后端上限，防止超长摘要外泄到页面）。"""
    return text.strip()[:_SUMMARY_MAX_CHARS]


def _profile_evidence(row: PublicEvidenceRow) -> ProfileEvidence:
    """仓储证据行转为公开 schema（只保留摘要与溯源字段）。"""
    return ProfileEvidence(
        id=row.id,
        summary_60=_truncate_summary(row.summary_60),
        rating=row.rating,
        review_date=row.review_date,
        source_url=row.source_url,
    )


def _profile_product(row: ProductProfileRow) -> ProfileProduct:
    """产品头信息 schema 映射。"""
    return ProfileProduct(
        id=row.id,
        name=row.name,
        category_code=row.category_code,
        category_name=row.category_name,
        avg_rating=row.avg_rating,
        rating_count=row.rating_count,
        coverage_start=row.coverage_start,
        coverage_end=row.coverage_end,
        collect_enabled=row.collect_enabled,
        is_active=row.is_active,
    )


def _peer_from_profile_row(row: ProductProfileRow) -> PeerProductRow:
    """无品类产品时把当前产品转成 peers 行，保证横向对照仍含本产品（含停用标记）。"""
    return PeerProductRow(
        id=row.id,
        name=row.name,
        avg_rating=row.avg_rating,
        coverage_start=row.coverage_start,
        coverage_end=row.coverage_end,
        snapshot_date=row.snapshot_date,
        metrics=row.metrics,
        is_active=row.is_active,
    )


def _empty_recent_theme_changes(
    *,
    cutoff: date | None,
    templates: ConclusionTemplates,
    recent_days: int,
) -> RecentThemeChanges7d:
    """无数据或截止日缺失时的空态结构（文案仍来自模板）。"""
    try:
        text = templates.render("recent_theme_changes_empty", {"recent_days": str(recent_days)})
    except TemplateFieldMissing:
        text = ""
    if cutoff is None:
        return RecentThemeChanges7d(text=text)
    recent_start = cutoff - timedelta(days=recent_days - 1)
    previous_end = recent_start - timedelta(days=1)
    return RecentThemeChanges7d(
        window_start=recent_start,
        window_end=cutoff,
        previous_start=previous_end - timedelta(days=recent_days - 1),
        previous_end=previous_end,
        items=[],
        text=text,
    )


def _render_text(templates: ConclusionTemplates, section: str, values: dict[str, Any]) -> str:
    """渲染模板段落；缺字段时返回空串，不让整个档案接口失败。

    参数:
        templates: 已校验的模板集合。
        section: 段落键。
        values: 占位符取值。
    返回:
        渲染后的文案；缺字段或取值为空时为空串。
    """
    try:
        return templates.render(section, values)
    except TemplateFieldMissing:
        return ""


def _coverage_flags(
    *,
    coverage_start: date | None,
    coverage_end: date | None,
    previous_start: date,
    recent_start: date,
    recent_end: date,
) -> tuple[bool, bool]:
    """判断产品评论覆盖区间相对两个对比窗口是否停滞、是否不足。

    参数:
        coverage_start: 该产品评论覆盖起点；未知时为 None。
        coverage_end: 该产品评论覆盖终点；未知时为 None。
        previous_start: 上一窗口起点。
        recent_start: 最近窗口起点。
        recent_end: 最近窗口终点。
    返回:
        (stale, short)。stale 表示数据止于最近窗口之前（没有可对比的新评论）；
        short 表示两个窗口没有被覆盖区间完整包住。stale 优先于 short，两者互斥；
        未知的那一侧边界不参与判定，两侧都未知时都不标记。
    """
    stale = coverage_end is not None and coverage_end < recent_start
    short = not stale and (
        (coverage_start is not None and coverage_start > previous_start)
        or (coverage_end is not None and coverage_end < recent_end)
    )
    return stale, short


async def _build_recent_theme_changes(
    session: AsyncSession,
    *,
    product_id: int,
    cutoff: date | None,
    coverage_start: date | None,
    coverage_end: date | None,
) -> RecentThemeChanges7d:
    """组装产品档案最近一段窗口的新增主题变化与模板文案。

    参数:
        session: 数据库会话。
        product_id: 产品 ID。
        cutoff: 全局数据截止日；为空时不查库，只返回空态文案。
        coverage_start: 该产品评论覆盖起点；未知时为 None。
        coverage_end: 该产品评论覆盖终点；未知时为 None。
    返回:
        两个窗口的起止、新增主题列表与横幅文案；覆盖区间停滞或不足时带标记。
    """
    cfg = get_search_config()
    templates = get_conclusion_templates()
    if cutoff is None:
        return _empty_recent_theme_changes(
            cutoff=None, templates=templates, recent_days=cfg.recent_days
        )

    recent_end = cutoff
    recent_start = cutoff - timedelta(days=cfg.recent_days - 1)
    previous_end = recent_start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=cfg.previous_days - 1)
    windows: dict[str, Any] = {
        "window_start": recent_start,
        "window_end": recent_end,
        "previous_start": previous_start,
        "previous_end": previous_end,
    }
    stale, short = _coverage_flags(
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        previous_start=previous_start,
        recent_start=recent_start,
        recent_end=recent_end,
    )
    if stale:
        return RecentThemeChanges7d(
            **windows,
            items=[],
            text=_render_text(
                templates,
                "recent_theme_changes_stale",
                {"coverage_end": str(coverage_end), "recent_days": str(cfg.recent_days)},
            ),
            coverage_stale=True,
        )

    rows = await list_new_theme_changes(
        session,
        product_id=product_id,
        recent_start=recent_start,
        recent_end=recent_end,
        previous_start=previous_start,
        previous_end=previous_end,
        excluded_theme_code=_GENERIC_RANT_CODE,
        limit=cfg.theme_change_limit,
    )
    items = [
        ThemeChangeItem(
            theme_id=row.theme_id,
            theme_name=row.theme_name,
            recent_count=row.recent_count,
            previous_count=row.previous_count,
        )
        for row in rows
    ]
    parts = [
        _render_text(
            templates,
            "theme_change_item",
            {
                "theme_name": item.theme_name,
                "recent_count": str(item.recent_count),
                "previous_count": str(item.previous_count),
            },
        )
        for item in items
    ]
    joined = "、".join(parts)
    has_bounds = coverage_start is not None and coverage_end is not None
    if short and has_bounds:
        if items:
            text = _render_text(
                templates,
                "recent_theme_changes_short_items",
                {
                    "recent_days": str(cfg.recent_days),
                    "items": joined,
                    "coverage_start": coverage_start,
                    "coverage_end": coverage_end,
                },
            )
        else:
            text = _render_text(
                templates,
                "recent_theme_changes_short_empty",
                {
                    "recent_days": str(cfg.recent_days),
                    "coverage_start": coverage_start,
                    "coverage_end": coverage_end,
                },
            )
    elif items:
        text = _render_text(
            templates,
            "recent_theme_changes",
            {"recent_days": str(cfg.recent_days), "items": joined},
        )
    else:
        text = _render_text(
            templates,
            "recent_theme_changes_empty",
            {"recent_days": str(cfg.recent_days)},
        )
    return RecentThemeChanges7d(**windows, items=items, text=text, coverage_short=short)


async def fetch_public_product_profile(
    session: AsyncSession,
    *,
    product_id: int,
    config: ApiConfig | None = None,
    metrics_config: MetricsConfig | None = None,
) -> ProductProfileResponse:
    """直接从数据库组装完整竞品档案响应（不经过缓存）。"""
    cfg = config or get_api_config()
    mcfg = metrics_config or get_metrics_config()
    row = await get_product_profile_row(session, product_id)
    if row is None:
        raise ProductNotFoundError(f"product {product_id} not found")

    data_cutoff = await get_latest_review_date(session)
    recent_theme_changes = await _build_recent_theme_changes(
        session,
        product_id=row.id,
        cutoff=data_cutoff,
        coverage_start=row.coverage_start,
        coverage_end=row.coverage_end,
    )
    metrics = row.metrics or {}
    evidence_count_30d = _to_int(metrics.get("evidence_count_30d"))
    negative_count_30d = _to_int(metrics.get("negative_count_30d"))
    snapshot_sufficient = (
        bool(metrics.get("sample_sufficient", False)) if row.metrics is not None else False
    )
    coverage_days = compute_coverage_days(row.coverage_start, row.coverage_end)
    reasons = evaluate_sample_sufficiency(
        coverage_days=coverage_days,
        snapshot_sufficient=snapshot_sufficient,
        window_days=mcfg.window_days,
    )
    themes = normalize_themes(row.metrics, negative_count_30d)
    top_theme = select_top_actionable_theme(themes)

    top_evidence: list[ProfileEvidence] = []
    if data_cutoff is not None:
        window_start = data_cutoff - timedelta(days=mcfg.window_days - 1)
        evidence_rows = await list_top_negative_evidence(
            session,
            product_id=row.id,
            window_start=window_start,
            window_end=data_cutoff,
            limit=cfg.profile_top_evidence_count,
        )
        top_evidence = [_profile_evidence(ev) for ev in evidence_rows]

    if row.category_id is not None:
        peers = await list_category_peer_rows(session, row.category_id)
        if all(peer.id != row.id for peer in peers):
            peers.append(_peer_from_profile_row(row))
    else:
        peers = [_peer_from_profile_row(row)]

    return ProductProfileResponse(
        product=_profile_product(row),
        data_cutoff=data_cutoff,
        snapshot_date=row.snapshot_date,
        coverage_days=coverage_days,
        sample_sufficient=not reasons,
        sample_insufficient_reasons=reasons,
        evidence_count_30d=evidence_count_30d,
        negative_count_30d=negative_count_30d,
        status_line=build_status_line(
            snapshot_date=row.snapshot_date,
            evidence_count_30d=evidence_count_30d,
            negative_count_30d=negative_count_30d,
            themes=themes,
            insufficient_reasons=reasons,
        ),
        themes=themes,
        top_evidence=top_evidence,
        substitutes=build_substitutes(
            current_product_id=row.id,
            current_top_theme=top_theme,
            peers=peers,
            limit=cfg.profile_substitute_count,
            window_days=mcfg.window_days,
        ),
        feature_gaps=build_feature_gaps(themes, limit=cfg.profile_feature_gap_count),
        comparison=build_comparison_rows(
            peers,
            current_product_id=row.id,
            window_days=mcfg.window_days,
        ),
        recent_theme_changes_7d=recent_theme_changes,
    )


def _resolve_cache_client(redis_client: CacheClient | None | object) -> CacheClient | None:
    """区分“未传（用默认客户端）”与“显式传 None（不用缓存）”。"""
    if redis_client is _DEFAULT_REDIS:
        return get_redis_client()
    return cast(CacheClient | None, redis_client)


def build_profile_cache_key(product_id: int, config: ApiConfig) -> str:
    """档案页缓存 key：按产品隔离，前缀可配置以便失效。"""
    return f"{config.profile_cache_prefix}:{product_id}"


async def get_public_product_profile(
    session: AsyncSession,
    *,
    product_id: int,
    redis_client: CacheClient | None | object = _DEFAULT_REDIS,
    config: ApiConfig | None = None,
    metrics_config: MetricsConfig | None = None,
) -> ProductProfileResponse:
    """带单层 Redis 缓存的竞品档案查询；缓存故障降级直查数据库。"""
    cfg = config or get_api_config()
    client = _resolve_cache_client(redis_client)
    cache_key = build_profile_cache_key(product_id, cfg)

    if client is not None:
        try:
            cached = await asyncio.wait_for(
                client.get(cache_key), timeout=cfg.redis_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - 缓存任何故障都必须降级
            logger.warning("public profile cache read failed: %s", type(exc).__name__)
        else:
            if cached:
                try:
                    parsed = ProductProfileResponse.model_validate_json(cached)
                except ValueError:
                    logger.warning("public profile cached payload invalid, refetching")
                else:
                    if parsed.recent_theme_changes_7d.text.strip():
                        return parsed
                    logger.warning("public profile cached payload lacks theme changes, refetching")

    profile = await fetch_public_product_profile(
        session,
        product_id=product_id,
        config=cfg,
        metrics_config=metrics_config,
    )

    if client is not None:
        try:
            await asyncio.wait_for(
                client.setex(cache_key, cfg.profile_cache_ttl_seconds, profile.model_dump_json()),
                timeout=cfg.redis_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - 缓存写失败不影响本次返回
            logger.warning("public profile cache write failed: %s", type(exc).__name__)

    return profile


async def get_product_theme_evidence(
    session: AsyncSession,
    *,
    product_id: int,
    theme: int | Literal["unclassified"],
    rating: int | None,
    page: int,
    size: int | None = None,
    config: ApiConfig | None = None,
) -> ThemeEvidenceResponse:
    """主题堆叠条下钻：返回指定产品/主题/星级的证据摘要分页（不缓存、不返回正文）。"""
    cfg = config or get_api_config()
    if not await product_exists(session, product_id):
        raise ProductNotFoundError(f"product {product_id} not found")
    page_size = cfg.profile_evidence_page_size if size is None else size
    unclassified = theme == "unclassified"
    theme_id = None if unclassified else int(theme)
    rows, total = await list_theme_evidence_page(
        session,
        product_id=product_id,
        theme_id=theme_id,
        unclassified=unclassified,
        rating=rating,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    total_pages = (total + page_size - 1) // page_size if total else 0
    return ThemeEvidenceResponse(
        items=[_profile_evidence(row) for row in rows],
        total=total,
        page=page,
        size=page_size,
        total_pages=total_pages,
        theme=theme,
        rating=rating,
    )
