"""DR-033 需求卡页纯函数单元测试：映射、角度配置、参照候选与证据分组。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.cluster_angles import ClusterAnglesConfig, load_cluster_angles_config, resolve_theme_angles
from app.repositories.public_cluster_detail import ClusterEvidenceRow, PeerProductRow
from app.services.public_cluster_detail import (
    build_reference_products,
    group_cluster_evidence,
    map_signal_label,
    map_trend_label,
)


def _peer(
    product_id: int,
    *,
    name: str = "同行产品",
    coverage_start: date = date(2026, 11, 1),
    coverage_end: date = date(2026, 12, 20),
    snapshot_sufficient: bool = True,
    themes: list[dict[str, Any]] | None = None,
    metrics_present: bool = True,
) -> PeerProductRow:
    metrics: dict[str, Any] | None = None
    if metrics_present:
        metrics = {"sample_sufficient": snapshot_sufficient, "themes": themes or []}
    return PeerProductRow(
        id=product_id,
        name=name,
        avg_rating=None,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        snapshot_date=date(2026, 12, 20),
        metrics=metrics,
    )


def test_signal_and_trend_labels_are_deterministic() -> None:
    assert map_signal_label("A") == "强信号"
    assert map_signal_label("B") == "中信号"
    assert map_signal_label("C") == "弱信号"
    assert map_signal_label(None) is None
    assert map_signal_label("X") is None
    assert map_trend_label("up") == "上升"
    assert map_trend_label("down") == "下降"
    assert map_trend_label("flat") == "持平"
    assert map_trend_label(None) is None


def test_angles_config_loads_and_falls_back_to_default(tmp_path: Path) -> None:
    path = tmp_path / "angles.yaml"
    path.write_text("default:\n  - 兜底方向\ntest_theme:\n  - 配置方向\n", encoding="utf-8")
    cfg = load_cluster_angles_config(path)
    assert resolve_theme_angles("test_theme", cfg) == ["配置方向"]
    assert resolve_theme_angles("unknown_theme", cfg) == []
    assert resolve_theme_angles(None, cfg) == ["兜底方向"]


def test_angles_config_rejects_invalid_shape(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("- 不是映射\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_cluster_angles_config(bad)

    bad_entry = tmp_path / "bad_entry.yaml"
    bad_entry.write_text("default:\n  - ''\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_cluster_angles_config(bad_entry)

    missing_default = tmp_path / "missing_default.yaml"
    missing_default.write_text("test_theme:\n  - 方向\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_cluster_angles_config(missing_default)

    too_many = tmp_path / "too_many.yaml"
    too_many.write_text("default:\n  - 一\n  - 二\n  - 三\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_cluster_angles_config(too_many)


def test_angles_empty_config_returns_empty_list() -> None:
    cfg = ClusterAnglesConfig(default=[], themes={"only": ["方向"]})
    assert resolve_theme_angles("missing", cfg) == []
    assert resolve_theme_angles("only", cfg) == ["方向"]


def test_reference_products_filter_sort_and_null_entry() -> None:
    peers = [
        _peer(
            1,
            themes=[
                {"theme_id": 13, "theme_code": "ads_wall", "gap_score": 10.0, "theme_share": 0.2}
            ],
        ),
        _peer(2),
        _peer(
            3,
            themes=[
                {"theme_id": 13, "theme_code": "ads_wall", "gap_score": 30.0, "theme_share": 0.4}
            ],
        ),
        _peer(4, coverage_start=date(2026, 12, 1), coverage_end=date(2026, 12, 20)),
        _peer(
            5,
            themes=[
                {"theme_id": 13, "theme_code": "ads_wall", "gap_score": 20.0, "theme_share": 0.3}
            ],
            snapshot_sufficient=False,
        ),
        _peer(6, metrics_present=False),
        _peer(
            7,
            themes=[
                {"theme_id": 13, "theme_code": "ads_wall", "gap_score": 25.0, "theme_share": 0.5}
            ],
        ),
    ]
    out = build_reference_products(
        peers,
        member_product_ids={7},
        theme_id=13,
        theme_code="ads_wall",
        theme_name="开屏与阻断",
        cluster_gap_score=40.0,
        window_days=30,
        limit=3,
    )
    assert [item.product_id for item in out] == [2, 1, 3]
    assert out[0].gap_score is None
    assert out[0].gap_label == "近 30 日无该主题负面记录"
    assert out[0].coverage_days == 50
    assert out[1].gap_score == 10.0
    assert out[1].theme_name == "开屏与阻断"
    assert out[1].gap_label is None

    assert (
        build_reference_products(
            peers,
            member_product_ids=set(),
            theme_id=None,
            theme_code="ads_wall",
            theme_name="开屏与阻断",
            cluster_gap_score=40.0,
            window_days=30,
            limit=3,
        )
        == []
    )
    assert (
        build_reference_products(
            peers,
            member_product_ids=set(),
            theme_id=13,
            theme_code="ads_wall",
            theme_name="开屏与阻断",
            cluster_gap_score=None,
            window_days=30,
            limit=3,
        )
        == []
    )
    assert (
        build_reference_products(
            peers,
            member_product_ids=set(),
            theme_id=13,
            theme_code="generic_rant",
            theme_name="泛化",
            cluster_gap_score=40.0,
            window_days=30,
            limit=3,
        )
        == []
    )


def test_group_cluster_evidence_preserves_order_and_total() -> None:
    rows = [
        ClusterEvidenceRow(
            id=11,
            product_id=1,
            product_name="甲",
            summary_60="甲一",
            rating=2,
            review_date=date(2026, 12, 10),
            source_url="https://example.com/11",
            product_total=3,
        ),
        ClusterEvidenceRow(
            id=10,
            product_id=1,
            product_name="甲",
            summary_60="甲二",
            rating=1,
            review_date=date(2026, 12, 9),
            source_url="https://example.com/10",
            product_total=3,
        ),
        ClusterEvidenceRow(
            id=9,
            product_id=2,
            product_name="乙",
            summary_60="乙一",
            rating=2,
            review_date=date(2026, 12, 11),
            source_url="https://example.com/9",
            product_total=2,
        ),
    ]
    groups = group_cluster_evidence(rows)
    assert [g.product_id for g in groups] == [1, 2]
    assert groups[0].total_count == 3
    assert [item.id for item in groups[0].items] == [11, 10]
    assert groups[1].total_count == 2
    assert [item.id for item in groups[1].items] == [9]
    assert group_cluster_evidence([]) == []
