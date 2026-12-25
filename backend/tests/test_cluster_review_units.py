"""M2 收口审核工具（最小发布 + 反证填写）的纯函数与配置单元测试。"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.models.theme import Cluster
from app.paths import find_config_file
from app.pipeline.cluster_config import load_cluster_config
from app.services.cluster_review import (
    ClusterReviewError,
    build_cluster_snapshot,
    clean_counter_evidence,
    collect_publish_blockers,
)


def _raw_config() -> dict:
    return yaml.safe_load(find_config_file("cluster.yaml").read_text(encoding="utf-8"))


def test_repo_review_config_defaults() -> None:
    """仓库 cluster.yaml 含收口审核工具默认值。"""
    cfg = load_cluster_config()
    assert cfg.publish_min_evidence == 5
    assert cfg.publish_min_products == 3
    assert cfg.publish_batch_max == 100
    assert cfg.counter_evidence_max_chars == 200


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("publish_min_evidence", 0),
        ("publish_min_evidence", 1.5),
        ("publish_min_products", 0),
        ("publish_batch_max", 0),
        ("publish_batch_max", 1001),
        ("counter_evidence_max_chars", 0),
        ("counter_evidence_max_chars", 2001),
    ],
)
def test_review_config_rejects_invalid_values(tmp_path: Path, field: str, value: object) -> None:
    """审核配置越界/非整数直接校验失败，不静默兜底。"""
    bad = _raw_config()
    bad[field] = value
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(bad, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_cluster_config(path)


def test_review_config_requires_new_keys(tmp_path: Path) -> None:
    """缺发布门槛/反证长度键必须报错，禁止静默用旧配置。"""
    missing = _raw_config()
    missing.pop("publish_min_evidence")
    path = tmp_path / "missing.yaml"
    path.write_text(yaml.safe_dump(missing, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_cluster_config(path)


def test_clean_counter_evidence_strips_and_keeps_chinese_punctuation() -> None:
    """反证去首尾空白；中文引号、括号与证据编号保留。"""
    raw = "  有用户说“还行”（证据 316）。 \n"
    assert clean_counter_evidence(raw, max_chars=200) == "有用户说“还行”（证据 316）。"
    assert clean_counter_evidence("a" * 200, max_chars=200) == "a" * 200


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("", "反证不能为空"),
        ("   \t ", "反证不能为空"),
        ("a" * 201, "反证不能超过 200 个字符"),
        ("第一行\n第二行", "反证不能包含控制字符"),
        ("带\x00空字符", "反证不能包含控制字符"),
        ("带\x7f删除符", "反证不能包含控制字符"),
    ],
)
def test_clean_counter_evidence_rejects_invalid(raw: str, message: str) -> None:
    """空串、超长、换行/控制字符均拒绝。"""
    with pytest.raises(ClusterReviewError, match=message):
        clean_counter_evidence(raw, max_chars=200)


def test_collect_publish_blockers_passes_and_lists_all_reasons() -> None:
    """发布门禁纯校验：达标无原因；不达标逐项给出中文原因。"""
    cfg = load_cluster_config()
    assert collect_publish_blockers("draft", 5, 3, cfg) == []
    assert collect_publish_blockers("draft", 4, 3, cfg) == ["证据不足 5 条（当前 4 条）"]
    assert collect_publish_blockers("draft", 5, 2, cfg) == ["覆盖产品不足 3 款（当前 2 款）"]
    reasons = collect_publish_blockers("draft", 4, 2, cfg)
    assert len(reasons) == 2
    published = collect_publish_blockers("published", 8, 4, cfg)
    assert len(published) == 1 and "仅草稿簇可发布" in published[0]
    archived = collect_publish_blockers("archived", 1, 1, cfg)
    assert len(archived) == 3


def test_build_cluster_snapshot_serializes_dates_decimal_and_counter() -> None:
    """快照包含全部关键字段，日期/Decimal/时间可 JSON 序列化且不丢中文反证。"""
    cluster = Cluster(
        id=7,
        title="测试标题",
        one_liner="测试一句话",
        category_id=1,
        theme_id=2,
        scene_tags=["场景A"],
        audience_tags=["人群B"],
        counter_evidence="有用户说“也能接受”（证据 9671）。",
        status="published",
        version=3,
        gap_score=Decimal("57.73"),
        signal_level="A",
        trend="up",
        coverage_start=date(2026, 12, 1),
        coverage_end=date(2026, 12, 22),
        published_at=datetime(2026, 12, 26, 3, 0, tzinfo=UTC),
        published_by=9,
    )

    snap = build_cluster_snapshot(cluster, evidence_count=8, product_count=4)

    assert snap["id"] == 7 and snap["version"] == 3 and snap["status"] == "published"
    assert snap["counter_evidence"] == "有用户说“也能接受”（证据 9671）。"
    assert snap["evidence_count"] == 8 and snap["product_count"] == 4
    assert snap["gap_score"] == "57.73"
    assert snap["coverage_start"] == "2026-12-01"
    assert snap["coverage_end"] == "2026-12-22"
    assert snap["published_at"] == "2026-12-26T03:00:00+00:00"
    assert snap["published_by"] == 9
    assert snap["scene_tags"] == ["场景A"] and snap["audience_tags"] == ["人群B"]
    text = json.dumps(snap, ensure_ascii=False)
    assert "也能接受" in text and "57.73" in text
