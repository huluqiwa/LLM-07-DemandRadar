"""DR-052 机会简报判定/置信度纯函数单元测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.opportunity_config import OpportunityConfig, get_opportunity_config
from app.services.opportunity_brief import OpportunityMetrics, evaluate_verdict


def _metrics(**overrides: object) -> OpportunityMetrics:
    """构造一组满足“优先验证”的基线指标，按用例覆盖字段。"""
    base: dict[str, object] = {
        "gap_score": 45.0,
        "signal_level": "A",
        "trend": "up",
        "evidence_count": 12,
        "product_count": 3,
        "coverage_days": 30,
        "has_audience_tags": True,
        "has_scene_tags": True,
        "competitor_count": 2,
    }
    base.update(overrides)
    return OpportunityMetrics(**base)  # type: ignore[arg-type]


def test_priority_verdict_and_medium_confidence() -> None:
    """缺口/证据/产品/覆盖达标且趋势非下降 → 优先验证；样本未到高阈值 → 中置信度。"""
    result = evaluate_verdict(_metrics(), get_opportunity_config())
    assert result.code == "priority_validate"
    assert result.confidence == "medium"
    assert len(result.reasons) == 3
    assert result.data_gaps == []


def test_high_confidence_requires_large_sample_and_trend() -> None:
    """高置信度要求更大样本、更高信号与已知趋势。"""
    result = evaluate_verdict(
        _metrics(evidence_count=20, product_count=4, coverage_days=60),
        get_opportunity_config(),
    )
    assert result.confidence == "high"


def test_high_confidence_is_downgraded_when_trend_missing() -> None:
    """趋势缺失不能算高置信度；同时列入数据缺口。"""
    result = evaluate_verdict(
        _metrics(evidence_count=20, product_count=4, coverage_days=60, trend=None),
        get_opportunity_config(),
    )
    assert result.confidence == "low"
    assert "趋势样本不足" in result.data_gaps


def test_hold_when_sample_too_small() -> None:
    """证据低于下限 → 暂不投入 + 低置信度。"""
    result = evaluate_verdict(_metrics(evidence_count=4), get_opportunity_config())
    assert result.code == "hold"
    assert result.confidence == "low"


def test_observe_when_trend_down() -> None:
    """趋势下降时不进入优先验证，转为持续观察。"""
    result = evaluate_verdict(_metrics(trend="down"), get_opportunity_config())
    assert result.code == "observe"


def test_data_gaps_are_explicit() -> None:
    """标签/趋势/覆盖/竞品/反证缺口逐条列出，不用模型猜。"""
    result = evaluate_verdict(
        _metrics(
            trend=None,
            coverage_days=10,
            competitor_count=0,
            has_audience_tags=False,
            has_scene_tags=False,
        ),
        get_opportunity_config(),
    )
    assert "运营尚未标注人群/场景" in result.data_gaps
    assert "趋势样本不足" in result.data_gaps
    assert "覆盖天数不足 30 天" in result.data_gaps
    assert "暂无可比竞品快照" in result.data_gaps
    assert "存在反证记录，需在验证阶段确认边界" not in result.data_gaps


def test_partial_tag_gap_is_specific() -> None:
    """只缺场景标签时不能笼统说“人群/场景都未标注”。"""
    result = evaluate_verdict(_metrics(has_scene_tags=False), get_opportunity_config())
    assert "运营尚未标注场景" in result.data_gaps
    assert "运营尚未标注人群/场景" not in result.data_gaps
    assert result.confidence == "low"


def test_config_rejects_out_of_range_evidence_limit_and_ttl() -> None:
    """证据条数必须 3–5、缓存 TTL 至少 1 秒，避免 0 秒缓存或只展示 1 条。"""
    base = get_opportunity_config().model_dump()
    with pytest.raises(ValidationError):
        OpportunityConfig.model_validate({**base, "evidence_limit": 1})
    with pytest.raises(ValidationError):
        OpportunityConfig.model_validate({**base, "cache_ttl_seconds": 0})


def test_config_requires_three_verdict_templates() -> None:
    """配置缺判定模板时启动即失败，不能带病运行。"""
    with pytest.raises(ValidationError):
        OpportunityConfig.model_validate(
            {
                "verdict_notes": {"priority_validate": "x"},
                "validation_templates": {"priority_validate": ["x"]},
            }
        )
