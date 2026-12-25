"""DR-022 归簇纯函数与配置的单元测试（不碰数据库、不调网络）。"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.pipeline.cluster_config import load_cluster_config
from app.pipeline.clustering import (
    EvidencePoint,
    PairEdge,
    assign_clusters,
    is_threshold_met,
)


def _points(*ids: int) -> list[EvidencePoint]:
    return [EvidencePoint(i) for i in ids]


# ------------------------------------------------------------------ 阈值边界


def test_threshold_boundary_inclusive_with_float_tolerance() -> None:
    """0.85 边界入簇；0.8499999999 仍按容差算达标；0.849 明确不达标。"""
    assert is_threshold_met(0.85, 0.85) is True
    assert is_threshold_met(0.85 - 1e-10, 0.85) is True
    assert is_threshold_met(0.8499, 0.85) is False
    assert is_threshold_met(0.9, 0.85) is True


def test_empty_input_returns_no_clusters() -> None:
    """空输入返回空列表，不报错。"""
    assert assign_clusters([], [], 0.85) == []


def test_single_point_becomes_single_member_cluster() -> None:
    """单条证据单独成簇，锚点是自己。"""
    plans = assign_clusters(_points(7), [], 0.85)
    assert len(plans) == 1
    assert plans[0].anchor_evidence_id == 7
    assert plans[0].member_ids == (7,)


# ------------------------------------------------------------------ 合并 / 不合并


def test_same_group_similarity_090_merges_into_one_cluster() -> None:
    """两条证据相似度 0.9（>=0.85）→ 同一簇，锚点为较小 ID，成员升序。"""
    plans = assign_clusters(_points(2, 1), [PairEdge(1, 2, 0.9)], 0.85)
    assert len(plans) == 1
    assert plans[0].anchor_evidence_id == 1
    assert plans[0].member_ids == (1, 2)


def test_similarity_below_threshold_does_not_merge() -> None:
    """0.849 < 0.85 → 不合并，各自成簇。"""
    plans = assign_clusters(_points(1, 2), [PairEdge(1, 2, 0.849)], 0.85)
    assert [p.member_ids for p in plans] == [(1,), (2,)]


def test_threshold_edge_exactly_085_merges() -> None:
    """恰为 0.85 的边算达标。"""
    plans = assign_clusters(_points(1, 2), [PairEdge(1, 2, 0.85)], 0.85)
    assert [p.member_ids for p in plans] == [(1, 2)]


def test_different_groups_never_get_edges_and_stay_separate() -> None:
    """不同品类/主题不产生边（边由 SQL 按组生成）→ 即使同 ID 区间也各自成簇。"""
    plans = assign_clusters(_points(1, 2, 3), [PairEdge(1, 2, 0.99)], 0.85)
    assert [p.member_ids for p in plans] == [(1, 2), (3,)]


# ------------------------------------------------------------------ 非链式 / 确定性


def test_no_chaining_when_middle_bridges_two_unrelated_points() -> None:
    """A~B、B~C 达标但 A!~C：B 并入 A 的簇，C 不能经 B 桥接进 A 簇，只能单独成簇。"""
    edges = [PairEdge(1, 2, 0.9), PairEdge(2, 3, 0.9)]
    plans = assign_clusters(_points(1, 2, 3), edges, 0.85)
    assert [p.member_ids for p in plans] == [(1, 2), (3,)]
    assert plans[0].anchor_evidence_id == 1
    assert plans[1].anchor_evidence_id == 3


def test_order_of_points_and_edges_does_not_change_result() -> None:
    """输入乱序不影响归簇结果（确定性、可复现）。"""
    edges = [PairEdge(1, 2, 0.9), PairEdge(2, 3, 0.9), PairEdge(1, 4, 0.95), PairEdge(4, 5, 0.86)]
    first = assign_clusters(_points(1, 2, 3, 4, 5), edges, 0.85)
    second = assign_clusters(
        _points(5, 3, 1, 4, 2),
        list(reversed(edges)),
        0.85,
    )
    assert first == second
    assert [p.member_ids for p in first] == [(1, 2, 4), (3,), (5,)]


def test_best_similarity_candidate_cluster_wins() -> None:
    """一条证据同时与两个簇的锚点有边：选相似度更高的那个簇，而不是先建的簇。"""
    # 1 与 2 不相似，各自为簇；3 与锚点 1 相似度 0.86，与锚点 2 相似度 0.95 → 进 2 的簇。
    edges = [PairEdge(1, 3, 0.86), PairEdge(2, 3, 0.95)]
    plans = assign_clusters(_points(1, 2, 3), edges, 0.85)
    assert [p.member_ids for p in plans] == [(1,), (2, 3)]


def test_tie_similarity_picks_earlier_cluster_smaller_id() -> None:
    """相似度并列时选更早创建（锚点/簇 ID 更小）的簇。"""
    edges = [PairEdge(1, 3, 0.9), PairEdge(2, 3, 0.9)]
    plans = assign_clusters(_points(1, 2, 3), edges, 0.85)
    assert [p.member_ids for p in plans] == [(1, 3), (2,)]


def test_duplicate_edges_use_max_similarity_and_ignore_self_loop() -> None:
    """同一对点多条边取最大相似度；自环与外部点边被忽略。"""
    edges = [
        PairEdge(1, 2, 0.7),
        PairEdge(1, 2, 0.92),
        PairEdge(2, 1, 0.91),  # 反向重复，取最大仍为 0.92
        PairEdge(1, 1, 0.99),
        PairEdge(1, 99, 0.99),  # 99 不在待处理点中
    ]
    plans = assign_clusters(_points(1, 2), edges, 0.85)
    assert [p.member_ids for p in plans] == [(1, 2)]


def test_member_with_no_direct_edge_to_member_but_anchor_edge_merges() -> None:
    """A~B、A~C 达标：B、C 都直接连锚点 A，同簇。"""
    edges = [PairEdge(1, 2, 0.9), PairEdge(1, 3, 0.88)]
    plans = assign_clusters(_points(1, 2, 3), edges, 0.85)
    assert [p.member_ids for p in plans] == [(1, 2, 3)]


# ------------------------------------------------------------------ 配置读取


def _config_dict() -> dict:
    return {
        "similarity_threshold": 0.85,
        "one_liner_min_evidence": 5,
        "one_liner_min_products": 3,
        "one_liner_max_evidence": 8,
        "one_liner_max_input_chars": 800,
        "one_liner_max_chars": 60,
        "llm_max_retries": 1,
        "llm_http_max_retries": 2,
        "llm_http_backoff_base_seconds": 1.0,
        "llm_http_backoff_max_seconds": 8.0,
        "llm_trace_path": "logs/llm_calls.jsonl",
        "publish_min_evidence": 5,
        "publish_min_products": 3,
        "publish_batch_max": 100,
        "counter_evidence_max_chars": 200,
    }


def test_repo_cluster_yaml_loads_with_expected_defaults() -> None:
    """仓库内 config/cluster.yaml 默认可读且符合简报 §7。"""
    cfg = load_cluster_config()
    assert cfg.similarity_threshold == 0.85
    assert cfg.one_liner_min_evidence == 5
    assert cfg.one_liner_min_products == 3
    assert cfg.one_liner_max_evidence == 8
    assert cfg.one_liner_max_input_chars == 800
    assert cfg.one_liner_max_chars == 60
    assert cfg.llm_max_retries == 1
    assert cfg.llm_trace_path == "logs/llm_calls.jsonl"


def test_cluster_config_rejects_invalid_values(tmp_path: Path) -> None:
    """阈值越界 / 缺少字段 → 报错，不静默用默认值。"""
    bad = _config_dict()
    bad["similarity_threshold"] = 1.5
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(bad, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_cluster_config(path)

    missing = _config_dict()
    missing.pop("similarity_threshold")
    path.write_text(yaml.safe_dump(missing, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_cluster_config(path)


def test_cluster_config_rejects_max_evidence_over_ladder_limit(tmp_path: Path) -> None:
    """送模型证据条数上限不得超过 8（AGENTS §5.0 硬约束）。"""
    bad = _config_dict()
    bad["one_liner_max_evidence"] = 9
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(bad, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_cluster_config(path)
