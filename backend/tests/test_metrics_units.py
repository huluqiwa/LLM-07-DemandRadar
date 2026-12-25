"""DR-023 指标纯函数与配置单元测试。

覆盖 GWT-1 公式样例、GWT-3 信号强度边界、舍入/分档/趋势/簇加权与配置校验。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.pipeline.metrics import (
    assign_gap_grade,
    compute_cluster_gap,
    compute_gap_components,
    compute_signal_level,
    compute_trend,
    round_half_up,
)
from app.pipeline.metrics_config import (
    GradeThresholds,
    MetricsConfig,
    MetricSignalConfig,
    load_metrics_config,
)


def _cfg() -> MetricsConfig:
    return load_metrics_config()


def test_gwt1_reference_example_exact_formula() -> None:
    """GWT-1：20/100 差评、最后一条 0 天前 -> gap_score≈8.81。"""
    res = compute_gap_components(cnt_30d=20, neg_30d=100, days_since_last=0, config=_cfg())
    assert res.theme_share == pytest.approx(0.2)
    assert res.volume == pytest.approx(0.440740, abs=1e-5)
    assert res.freshness == pytest.approx(1.0)
    assert res.unresolved == pytest.approx(1.0)
    assert res.gap_raw == pytest.approx(0.088148, abs=1e-5)
    assert res.gap_score == pytest.approx(8.81, abs=0.01)


def test_gap_zero_when_no_counts_or_negative_reviews() -> None:
    """分子/分母为 0 时返回 0，不产生 NaN。"""
    cfg = _cfg()
    a = compute_gap_components(cnt_30d=0, neg_30d=100, days_since_last=0, config=cfg)
    assert a.gap_score == 0.0 and a.gap_raw == 0.0 and a.volume == 0.0 and a.freshness == 0.0
    b = compute_gap_components(cnt_30d=0, neg_30d=0, days_since_last=None, config=cfg)
    assert b.gap_score == 0.0 and b.theme_share == 0.0
    c = compute_gap_components(cnt_30d=5, neg_30d=0, days_since_last=1, config=cfg)
    assert c.gap_score == 0.0 and c.theme_share == 0.0


def test_volume_caps_at_one() -> None:
    """volume 在 1000 条封顶为 1。"""
    cfg = _cfg()
    assert compute_gap_components(
        cnt_30d=1000, neg_30d=1000, days_since_last=0, config=cfg
    ).volume == pytest.approx(1.0)
    assert compute_gap_components(
        cnt_30d=5000, neg_30d=5000, days_since_last=0, config=cfg
    ).volume == pytest.approx(1.0)


def test_freshness_half_life_and_decay() -> None:
    """freshness 半衰期 14 天：14 天=0.5，28 天=0.25；无日期=0。"""
    cfg = _cfg()
    assert compute_gap_components(20, 100, 14, cfg).freshness == pytest.approx(0.5)
    assert compute_gap_components(20, 100, 28, cfg).freshness == pytest.approx(0.25)
    assert compute_gap_components(20, 100, None, cfg).freshness == 0.0


def test_round_half_up_not_bankers_rounding() -> None:
    """ROUND_HALF_UP：1.005 -> 1.01，2.675 -> 2.68（不走 Python round 的银行家舍入）。"""
    assert round_half_up(1.005, 2) == 1.01
    assert round_half_up(2.675, 2) == 2.68
    assert round_half_up(1.004, 2) == 1.0
    assert round_half_up(-1.005, 2) == -1.01


@pytest.mark.parametrize(
    ("score", "grade"),
    [
        (70.0, "极高"),
        (69.99, "高"),
        (50.0, "高"),
        (49.99, "中"),
        (30.0, "中"),
        (29.99, "低"),
        (15.0, "低"),
        (14.99, "观察"),
        (0.0, "观察"),
        (None, None),
    ],
)
def test_gap_grade_boundaries(score: float | None, grade: str | None) -> None:
    """分档边界左闭右开：>=70 极高 / 50~69.99 高 / 30~49.99 中 / 15~29.99 低 / <15 观察。"""
    assert assign_gap_grade(score, _cfg().grade_thresholds) == grade


@pytest.mark.parametrize(
    ("evidence_count", "product_count", "level"),
    [
        (10, 3, "A"),
        (38, 4, "A"),
        (8, 2, "B"),
        (9, 3, "B"),
        (5, 2, "B"),
        (10, 2, "C"),  # design §4.3 字面口径：A 不满足，B 的证据数上限是 9
        (9, 4, "C"),  # 产品数超过 B 的上限且不满足 A 的 10 条证据
        (4, 3, "C"),
        (1, 1, "C"),
        (0, 0, "C"),
    ],
)
def test_signal_level_rules(evidence_count: int, product_count: int, level: str) -> None:
    """GWT-3 与边界：A 证据>=10且产品>=3；B 证据5~9且产品2~3；其余 C。"""
    assert compute_signal_level(evidence_count, product_count, _cfg().signal) == level


def test_trend_threshold_and_small_sample() -> None:
    """趋势：任一侧 <3 置空；>+10% up，<-10% down，其余 flat（边界 +10% 为 flat）。"""
    cfg = _cfg()
    assert compute_trend(12, 10, cfg).trend == "up"
    assert compute_trend(11, 10, cfg).trend == "flat"
    assert compute_trend(9, 10, cfg).trend == "flat"
    assert compute_trend(8, 10, cfg).trend == "down"
    assert compute_trend(5, 2, cfg).trend is None
    assert compute_trend(2, 5, cfg).trend is None
    assert compute_trend(0, 0, cfg).trend is None
    up = compute_trend(12, 10, cfg)
    assert up.change_rate == pytest.approx(0.2)
    assert up.recent == 12 and up.previous == 10


def test_cluster_gap_weighted_average_rounding() -> None:
    """簇级 gap = 各产品 gap_score 按证据条数加权平均后 ROUND_HALF_UP 两位。"""
    assert compute_cluster_gap([(8.81, 20), (50.0, 5)]) == pytest.approx(17.05)
    assert compute_cluster_gap([]) is None
    assert compute_cluster_gap([(50.0, 0)]) is None


def test_load_default_config_from_repo() -> None:
    """仓库 config/metrics.yaml 可读且关键默认值正确。"""
    cfg = load_metrics_config()
    assert cfg.schema_version == 1
    assert cfg.window_days == 30
    assert cfg.negative_max_rating == 3
    assert cfg.min_sample_evidence == 30
    assert cfg.freshness_half_life_days == 14.0
    assert cfg.grade_thresholds.extreme == 70
    assert cfg.signal.a_min_evidence == 10 and cfg.signal.a_min_products == 3
    assert cfg.signal.b_min_evidence == 5 and cfg.signal.b_max_evidence == 9


def test_invalid_config_rejected(tmp_path: Path) -> None:
    """缺字段、阈值乱序、区间重叠、除数为 0 直接报校验错误。"""
    cfg = load_metrics_config()
    full = cfg.model_dump()
    missing = full.copy()
    missing.pop("window_days")
    bad = tmp_path / "bad_missing.yaml"
    bad.write_text(json.dumps(missing, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_metrics_config(bad)

    with pytest.raises(ValidationError):
        GradeThresholds(extreme=50, high=70, mid=30, low=15)

    sig = cfg.signal.model_dump()
    with pytest.raises(ValidationError):
        MetricSignalConfig(**(sig | {"b_min_evidence": 10, "b_max_evidence": 5}))
    with pytest.raises(ValidationError):
        MetricSignalConfig(**(sig | {"a_min_evidence": 8, "b_max_evidence": 9}))

    with pytest.raises(ValidationError):
        MetricsConfig(**(full | {"volume_divisor": 0}))
    with pytest.raises(ValidationError):
        MetricsConfig(**(full | {"trend_window_days": 16, "window_days": 30}))
    with pytest.raises(FileNotFoundError):
        load_metrics_config(tmp_path / "missing.yaml")
