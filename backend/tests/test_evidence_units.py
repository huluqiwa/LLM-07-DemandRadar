"""DR-013 清洗归一的纯函数单元测试（GWT-1 / GWT-5 + 容错边界）。

不连数据库、不连网络：只测 `app.pipeline.normalize` 的规则函数与
`app.pipeline.config` 的 `evidence.yaml` 读取。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.pipeline.config import load_evidence_config
from app.pipeline.normalize import (
    build_evidence_values,
    clean_body,
    compute_dedup_hash,
    hash_author,
    make_summary_60,
)


def _entry(
    *,
    review_id: str = "r1",
    updated: str = "2026-12-11T22:30:00-07:00",
    content: str = "广告太多，点不进去主页",
    rating: str | None = "1",
    author_uri: str | None = "https://itunes.apple.com/cn/reviews/id2005280746",
    version: str | None = "5.2.6",
    link: str | None = "https://itunes.apple.com/cn/review?id=1483024444&type=Purple%20Software",
) -> dict:
    """构造一条与真实 iTunes RSS 同形状的 entry。"""
    entry: dict = {
        "id": {"label": review_id},
        "content": {"label": content},
        "updated": {"label": updated},
    }
    if rating is not None:
        entry["im:rating"] = {"label": rating}
    if author_uri is not None:
        entry["author"] = {"uri": {"label": author_uri}, "name": {"label": "某用户"}}
    if version is not None:
        entry["im:version"] = {"label": version}
    if link is not None:
        entry["link"] = {"attributes": {"href": link}}
    return entry


# ------------------------------------------------------------------ GWT-1


def test_gwt1_review_date_is_utc8_and_published_raw_kept() -> None:
    """GWT-1：2026-12-11T22:30:00-07:00 → UTC+8 的 2026-12-12；published_raw 留原串。"""
    values = build_evidence_values(
        product_id=7,
        track_id=1483024444,
        source_ref="r1",
        payload=_entry(updated="2026-12-11T22:30:00-07:00"),
        tz_name="Asia/Shanghai",
        country="cn",
        body_max_chars=1000,
        summary_max_chars=60,
    )
    assert values is not None
    assert values["review_date"] == date(2026, 12, 12)
    assert values["published_raw"] == "2026-12-11T22:30:00-07:00"


def test_build_maps_fields_and_defaults() -> None:
    """字段映射：rating / app_version / source_url / source / channel / env / theme / embedding。"""
    values = build_evidence_values(
        product_id=7,
        track_id=1483024444,
        source_ref="r1",
        payload=_entry(),
        tz_name="Asia/Shanghai",
        country="cn",
        body_max_chars=1000,
        summary_max_chars=60,
    )
    assert values is not None
    assert values["product_id"] == 7
    assert values["source"] == "appstore_review"
    assert values["channel"] == "app_store"
    assert values["source_ref"] == "r1"
    assert values["rating"] == 1
    assert values["app_version"] == "5.2.6"
    assert values["env"] == "live"
    assert values["lang"] == "zh"
    assert values["theme_id"] is None
    assert values["embedding"] is None
    assert (
        values["source_url"]
        == "https://itunes.apple.com/cn/review?id=1483024444&type=Purple%20Software"
    )
    assert len(values["author_hash"]) == 64
    assert values["body"] == "广告太多，点不进去主页"
    assert values["summary_60"] == "广告太多，点不进去主页"
    assert len(values["summary_60"]) <= 60


# ------------------------------------------------------------------ 清洗规则


def test_clean_body_strips_control_and_collapses_whitespace() -> None:
    """去控制字符、折叠空白、去首尾空白。"""
    assert clean_body("  广告\x00太多\n\t 真的  ", max_chars=1000) == "广告太多 真的"


def test_clean_body_truncates_to_max_chars() -> None:
    """超长正文截断至 1000 字（不按字节）。"""
    cleaned = clean_body("字" * 1500, max_chars=1000)
    assert len(cleaned) == 1000


def test_summary_60_removes_emoji_and_caps_length() -> None:
    """摘要去 emoji、不超过 60 字、超长时 59 字 + 省略号（总长 60）。"""
    short = make_summary_60("广告太多😡🔥 根本用不了", limit=60)
    assert "😡" not in short and "🔥" not in short
    assert "广告太多" in short and "根本用不了" in short
    assert len(short) <= 60

    long_text = "字" * 80
    summary = make_summary_60(long_text, limit=60)
    assert len(summary) == 60
    assert summary == "字" * 59 + "…"


def test_summary_60_falls_back_when_text_is_all_emoji() -> None:
    """全 emoji 评论：去掉后为空时退回原文截断，不产生空摘要。"""
    summary = make_summary_60("🔥🔥🔥🔥", limit=60)
    assert summary != ""
    assert len(summary) <= 60


# ------------------------------------------------------------------ dedup_hash


def test_dedup_hash_stable_and_sensitive() -> None:
    """同输入同哈希；product / 日期 / 正文变化则哈希变；正文 120 字之后差异不影响。"""
    h1 = compute_dedup_hash(
        product_id=1, author_hash="a" * 64, review_date=date(2026, 12, 12), body="广告太多"
    )
    h2 = compute_dedup_hash(
        product_id=1, author_hash="a" * 64, review_date=date(2026, 12, 12), body="广告太多"
    )
    assert (
        h1
        == h2
        == compute_dedup_hash(
            product_id=1, author_hash="a" * 64, review_date=date(2026, 12, 12), body="广告太多"
        )
    )
    assert len(h1) == 64
    assert h1 != compute_dedup_hash(
        product_id=2, author_hash="a" * 64, review_date=date(2026, 12, 12), body="广告太多"
    )
    assert h1 != compute_dedup_hash(
        product_id=1, author_hash="a" * 64, review_date=date(2026, 12, 13), body="广告太多"
    )
    assert h1 != compute_dedup_hash(
        product_id=1, author_hash="a" * 64, review_date=date(2026, 12, 12), body="广告太多!"
    )

    prefix = "字" * 120
    same_prefix_a = compute_dedup_hash(
        product_id=1, author_hash="a", review_date=date(2026, 12, 12), body=prefix + "甲"
    )
    same_prefix_b = compute_dedup_hash(
        product_id=1, author_hash="a", review_date=date(2026, 12, 12), body=prefix + "乙"
    )
    assert same_prefix_a == same_prefix_b  # 只取 body[:120]


def test_hash_author_is_sha256_of_raw_identifier_and_none_for_empty() -> None:
    """作者哈希：对原始标识做 sha256（不存原文）；空值返回 None。"""
    assert hash_author("abc") == hash_author("abc")
    assert len(hash_author("abc") or "") == 64
    assert hash_author("abc") != "abc"
    assert hash_author(None) is None
    assert hash_author("   ") is None


# ------------------------------------------------------------------ 容错边界


def test_build_tolerates_bad_rating_and_missing_author() -> None:
    """rating 越界/缺失 → NULL；无作者 → author_hash NULL，仍能生成 dedup_hash。"""
    for bad_rating in ("6", "0", "abc"):
        values = build_evidence_values(
            product_id=1,
            track_id=10,
            source_ref="r",
            payload=_entry(rating=bad_rating, author_uri=None),
            tz_name="Asia/Shanghai",
            country="cn",
            body_max_chars=1000,
            summary_max_chars=60,
        )
        assert values is not None
        assert values["rating"] is None
        assert values["author_hash"] is None
        assert len(values["dedup_hash"]) == 64


def test_build_fallback_source_url_when_link_missing() -> None:
    """link 缺失 → 回退到应用页 URL（TD-017：RSS 链接只到应用评论页）。"""
    values = build_evidence_values(
        product_id=1,
        track_id=123456,
        source_ref="r",
        payload=_entry(link=None),
        tz_name="Asia/Shanghai",
        country="cn",
        body_max_chars=1000,
        summary_max_chars=60,
    )
    assert values is not None
    assert values["source_url"] == "https://apps.apple.com/cn/app/id123456"


@pytest.mark.parametrize(
    "payload",
    [
        {"id": {"label": "r1"}},  # 无 updated / content
        _entry(content="   "),  # 空正文
        _entry(updated="not-a-date"),  # 时间非法
        _entry(updated="2026-12-11T22:30:00"),  # 无时区
    ],
)
def test_build_returns_none_for_unusable_payload(payload: dict) -> None:
    """不可用 payload 返回 None（由上层计 skipped），不抛异常中断整批。"""
    assert (
        build_evidence_values(
            product_id=1,
            track_id=10,
            source_ref="r",
            payload=payload,
            tz_name="Asia/Shanghai",
            country="cn",
            body_max_chars=1000,
            summary_max_chars=60,
        )
        is None
    )


# ------------------------------------------------------------------ 配置


def test_evidence_config_defaults() -> None:
    """`config/evidence.yaml` 能读到约定阈值（截断 1000 / 摘要 60 / 嵌入 300）。"""
    cfg = load_evidence_config()
    assert cfg.body_max_chars == 1000
    assert cfg.summary_max_chars == 60
    assert cfg.embed_max_chars == 300
