"""指标计算纯函数（DR-023）。

所有公式只做确定性计算、不做任何 IO、不调用模型（AGENTS 3.6）：
- 缺口分：`theme_share * volume * freshness * unresolved`，两位小数 ROUND_HALF_UP；
- 分档：极高/高/中/低/观察；
- 信号强度：A/B/C（design.md §4.3 字面口径）；
- 趋势：近 N 日对前 N 日，任一侧样本不足置空；
- 簇级缺口分：产品分按簇内证据条数加权平均。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.pipeline.metrics_config import GradeThresholds, MetricsConfig, MetricSignalConfig


@dataclass(frozen=True, slots=True)
class GapComponents:
    """一个「产品 × 主题」缺口分的全部中间量与结果。"""

    cnt_30d: int
    neg_30d: int
    theme_share: float
    volume: float
    freshness: float
    unresolved: float
    gap_raw: float
    gap_score: float


@dataclass(frozen=True, slots=True)
class TrendComputation:
    """一个簇的趋势计算结果。"""

    recent: int
    previous: int
    change_rate: float | None
    trend: str | None


def round_half_up(value: float | Decimal, places: int = 2) -> float:
    """四舍五入（ROUND_HALF_UP），避免 Python/Binary float 的银行家舍入偏差。

    参数:
        value: 待舍入数值；float 先转十进制字符串，避免二进制表示误差。
        places: 保留小数位数。
    返回:
        舍入后的 float（可直接写入 JSONB 与 Numeric 字段）。
    """
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    quantum = Decimal(1).scaleb(-places)
    return float(dec.quantize(quantum, rounding=ROUND_HALF_UP))


def _compute_volume(cnt_30d: int, volume_divisor: float) -> float:
    """体量分：min(1, log10(1 + cnt) / divisor)，cnt<=0 时为 0。"""
    if cnt_30d <= 0:
        return 0.0
    return min(1.0, math.log10(1 + cnt_30d) / volume_divisor)


def _compute_freshness(days_since_last: int | None, half_life_days: float) -> float:
    """新鲜度：0.5 ** (days / half_life)；无记录或负天数按 0 处理。"""
    if days_since_last is None or days_since_last < 0:
        return 0.0
    return float(0.5 ** (days_since_last / half_life_days))


def compute_gap_components(
    cnt_30d: int,
    neg_30d: int,
    days_since_last: int | None,
    config: MetricsConfig,
) -> GapComponents:
    """计算产品×主题缺口分。

    参数:
        cnt_30d: 近 30 日该产品该主题的负面评论条数。
        neg_30d: 近 30 日该产品的全部负面评论条数（含未归类主题）。
        days_since_last: 数据截止日减去该产品该主题最后一条负面评论日期；无记录传 None。
        config: 指标配置（含分母/半衰期/未解决系数）。
    返回:
        GapComponents（gap_score 已 ROUND_HALF_UP 两位）。
    """
    if cnt_30d <= 0 or neg_30d <= 0 or days_since_last is None:
        return GapComponents(
            cnt_30d=max(cnt_30d, 0),
            neg_30d=max(neg_30d, 0),
            theme_share=0.0,
            volume=0.0,
            freshness=0.0,
            unresolved=config.unresolved,
            gap_raw=0.0,
            gap_score=0.0,
        )
    theme_share = cnt_30d / neg_30d
    volume = _compute_volume(cnt_30d, config.volume_divisor)
    freshness = _compute_freshness(days_since_last, config.freshness_half_life_days)
    gap_raw = theme_share * volume * freshness * config.unresolved
    gap_score = round_half_up(100 * Decimal(str(gap_raw)), 2)
    return GapComponents(
        cnt_30d=cnt_30d,
        neg_30d=neg_30d,
        theme_share=theme_share,
        volume=volume,
        freshness=freshness,
        unresolved=config.unresolved,
        gap_raw=gap_raw,
        gap_score=gap_score,
    )


def assign_gap_grade(score: float | None, thresholds: GradeThresholds) -> str | None:
    """按配置阈值返回缺口分档中文标签；score=None 返回 None。"""
    if score is None:
        return None
    if score >= thresholds.extreme:
        return "极高"
    if score >= thresholds.high:
        return "高"
    if score >= thresholds.mid:
        return "中"
    if score >= thresholds.low:
        return "低"
    return "观察"


def compute_signal_level(
    evidence_count: int,
    product_count: int,
    config: MetricSignalConfig,
) -> str:
    """信号强度 A/B/C（按 design.md §4.3 字面条件判定）。"""
    if evidence_count >= config.a_min_evidence and product_count >= config.a_min_products:
        return "A"
    if (
        config.b_min_evidence <= evidence_count <= config.b_max_evidence
        and config.b_min_products <= product_count <= config.b_max_products
    ):
        return "B"
    return "C"


def compute_trend(
    recent: int,
    previous: int,
    config: MetricsConfig,
) -> TrendComputation:
    """趋势：任一侧少于 `trend_min_side_count` 置空；变化率 ±threshold 判 up/down/flat。"""
    if recent < config.trend_min_side_count or previous < config.trend_min_side_count:
        return TrendComputation(recent=recent, previous=previous, change_rate=None, trend=None)
    if previous <= 0:
        # 防御性分支：min_side_count >= 1 时 previous 必然 >=1，正常不会走到这里。
        return TrendComputation(recent=recent, previous=previous, change_rate=None, trend=None)
    rate = (Decimal(recent) - Decimal(previous)) / Decimal(previous)
    threshold = Decimal(str(config.trend_threshold))
    if rate > threshold:
        trend = "up"
    elif rate < -threshold:
        trend = "down"
    else:
        trend = "flat"
    return TrendComputation(
        recent=recent,
        previous=previous,
        change_rate=float(rate),
        trend=trend,
    )


def compute_cluster_gap(product_scores: Sequence[tuple[float, int]]) -> float | None:
    """簇级缺口分：产品分按簇内证据条数加权平均，ROUND_HALF_UP 两位。

    参数:
        product_scores: `(product_gap_score, cluster_evidence_count)` 列表。
    返回:
        加权平均分；无成员或总权重为 0 时返回 None。
    """
    total_weight = sum(weight for _, weight in product_scores if weight > 0)
    if total_weight <= 0:
        return None
    weighted = sum(
        Decimal(str(score)) * Decimal(weight) for score, weight in product_scores if weight > 0
    )
    return round_half_up(weighted / Decimal(total_weight), 2)
