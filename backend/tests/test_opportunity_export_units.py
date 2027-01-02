"""DR-054 证据包导出/分享纯函数单元测试。"""

from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from app.export_config import ExportConfig, load_export_config
from app.schemas.opportunity import (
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
from app.services.opportunity_export import (
    hash_token,
    render_export_json,
    render_markdown,
)


def _brief() -> OpportunityBriefResponse:
    return OpportunityBriefResponse(
        cluster_id=32,
        version=2,
        generated_at=datetime(2026, 12, 31, 3, 0, tzinfo=UTC),
        data_cutoff=date(2026, 12, 31),
        verdict=OpportunityVerdict(
            code="priority_validate",
            label="优先验证",
            confidence="medium",
            confidence_label="中",
            note="按当前证据，建议优先做用户验证，不直接进入立项。",
            reasons=["证据数量足够", "覆盖 3 款产品"],
            data_gaps=["运营尚未标注场景"],
        ),
        summary=OpportunitySummary(
            title="记账 App 广告太多 [需验证]",
            one_liner="用户被开屏广告打断，愿意为无广告版付费",
            category_code="accounting",
            category_name="记账理财",
            theme_code="ads_wall",
            theme_name="开屏与会员墙",
            evidence_count=12,
            product_count=3,
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 31),
            gap_score=45.5,
            gap_grade="高",
            signal_level="A",
            signal_label="强",
            trend="up",
            trend_label="上升",
            version=2,
        ),
        why_now=OpportunityWhyNow(
            trend="up",
            recent_evidence_count=7,
            recent_days=7,
            recent_scope="category_theme",
            coverage_start=date(2026, 11, 1),
            coverage_end=date(2026, 12, 31),
            note="最近 7 天同品类同主题新增 7 条证据",
        ),
        audience=OpportunityAudience(
            audience_tags=["高频记账用户"],
            scene_tags=[],
            note="运营尚未标注场景",
        ),
        alternatives=OpportunityAlternatives(
            items=[
                OpportunityAlternativeItem(
                    product_id=2,
                    name="丁低缺口",
                    gap_score=10.0,
                    theme_share=0.2,
                    gap_label="观察",
                )
            ],
            note="同品类同主题缺口推断，不是真实用户迁移数据",
        ),
        competitor_gap=OpportunityCompetitors(
            items=[
                OpportunityCompetitorItem(
                    product_id=1,
                    name="甲产品",
                    theme_share=0.8,
                    gap_score=55.0,
                    gap_label="高",
                )
            ],
            note="来自最近一次产品快照",
        ),
        wedge=OpportunityWedge(items=["无广告轻量版"], note="主题级配置模板，不是结论"),
        risks=OpportunityRisks(
            counter_evidence="有用户认为广告可接受",
            items=["公开评论样本有偏差"],
        ),
        validation=OpportunityValidation(
            items=["先做 5 个目标用户访谈"],
            note="验证动作模板",
        ),
        evidence=[
            OpportunityEvidenceItem(
                id=101,
                product_id=1,
                product_name="甲产品",
                rating=1,
                review_date=date(2026, 12, 20),
                summary_60="广告太多，已经换用 iCost 了",
                source_url="https://example.test/review/101",
            )
        ],
        structured_tags=OpportunityStructuredTags(
            items=[
                OpportunityStructuredTagItem(
                    tag_type="switching_intent",
                    label="迁移意图",
                    value="换用 iCost",
                    evidence_count=1,
                    evidence_ids=[101],
                )
            ]
        ),
        methodology=OpportunityMethodology(
            gap_score_note="缺口分是内部证据指标。",
            sample_note="评论为公开自选择样本。",
            version="brief-v1",
        ),
    )


def test_export_config_loads_and_validates() -> None:
    cfg = load_export_config()
    assert cfg.enabled is True
    assert cfg.share_ttl_days == 30
    assert not hasattr(cfg, "share_path")
    assert not hasattr(cfg, "print_path")
    with pytest.raises(ValidationError):
        ExportConfig.model_validate(
            {
                "share_ttl_days": 120,
                "share_min_ttl_days": 1,
                "share_max_ttl_days": 90,
            }
        )
    with pytest.raises(ValidationError):
        ExportConfig.model_validate({"filename_prefix": "bad prefix!"})


def test_markdown_contains_sections_links_and_no_secret() -> None:
    now = datetime(2027, 1, 3, 8, 0, tzinfo=UTC)
    text = render_markdown(_brief(), exported_at=now, cluster_id=32)
    assert "# 记账 App 广告太多 \\[需验证\\]" in text
    assert "数据截止：2026-12-31" in text
    assert "结论：**优先验证**（置信度：中）" in text
    assert "数据缺口：运营尚未标注场景" in text
    assert "迁移意图：换用 iCost（1 条；证据 #101）" in text
    assert "[E101]" in text
    assert "[广告太多，已经换用 iCost 了](https://example.test/review/101)" in text
    assert "不含评论正文" in text
    assert "甲产品 · 1 星 · 2026-12-20" in text


def test_markdown_escapes_and_skips_unsafe_urls() -> None:
    brief = _brief()
    evidence = brief.evidence[0].model_copy(update={"source_url": "javascript:alert(1)"})
    brief = brief.model_copy(update={"evidence": [evidence]})
    text = render_markdown(brief, exported_at=datetime(2027, 1, 3, tzinfo=UTC), cluster_id=32)
    assert "javascript:alert" not in text
    assert "[广告太多，已经换用 iCost 了]" not in text
    assert "广告太多，已经换用 iCost 了 — 甲产品" in text


def test_json_export_is_same_shape_with_meta() -> None:
    now = datetime(2027, 1, 3, 8, 0, tzinfo=UTC)
    payload = json.loads(render_export_json(_brief(), exported_at=now, cluster_id=32))
    assert payload["cluster_id"] == 32
    assert payload["summary"]["title"] == "记账 App 广告太多 [需验证]"
    assert payload["evidence"][0]["id"] == 101
    assert "body" not in payload["evidence"][0]
    assert payload["export_meta"]["note"].startswith("仅导出")
    assert payload["export_meta"]["cluster_id"] == 32
    assert payload["export_meta"]["data_cutoff"] == "2026-12-31"
    assert payload["export_meta"]["exported_at"] == now.isoformat()


def test_hash_token_is_deterministic_sha256() -> None:
    token = "A" * 43
    digest = hash_token(token)
    assert len(digest) == 64
    assert digest == hash_token(token)
    assert digest != token


def test_access_log_redaction_filter_hides_share_token() -> None:
    """GWT-6：uvicorn access 日志中的分享 token 必须被替换，不能落明文。"""
    import logging

    from app.log_redaction import (
        ShareTokenRedactionFilter,
        install_access_log_redaction,
        redact_share_token,
    )

    token = "B" * 43
    path = f"/api/shared/opportunities/{token}"
    assert token not in redact_share_token(path)
    assert "[redacted]" in redact_share_token(path)
    short_encoded = redact_share_token("/api/shared/opportunities/A%41?x=1")
    assert "A%41" not in short_encoded
    assert "/api/shared/opportunities/[redacted]?x=1" == short_encoded
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1234", "GET", path, "1.1", 200),
        None,
    )
    assert ShareTokenRedactionFilter().filter(record) is True
    message = record.getMessage()
    assert token not in message
    assert "/api/shared/opportunities/[redacted]" in message
    install_access_log_redaction()
    logger = logging.getLogger("uvicorn.access")
    count = sum(1 for item in logger.filters if isinstance(item, ShareTokenRedactionFilter))
    install_access_log_redaction()
    assert count >= 1
    assert sum(1 for item in logger.filters if isinstance(item, ShareTokenRedactionFilter)) == count

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1234", "GET", path, "1.1", 200)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
    captured = stream.getvalue()
    assert token not in captured
    assert "/api/shared/opportunities/[redacted]" in captured


def test_export_clips_summary_to_60_chars() -> None:
    """合规红线：即使上游摘要超长，Markdown/JSON 导出也必须截断到 60 字。"""
    brief = _brief()
    long_summary = "超" * 80
    evidence = brief.evidence[0].model_copy(update={"summary_60": long_summary})
    brief = brief.model_copy(update={"evidence": [evidence]})
    text = render_markdown(brief, exported_at=datetime(2027, 1, 3, tzinfo=UTC), cluster_id=32)
    assert "超" * 60 in text
    assert "超" * 61 not in text
    payload = json.loads(
        render_export_json(brief, exported_at=datetime(2027, 1, 3, tzinfo=UTC), cluster_id=32)
    )
    assert len(payload["evidence"][0]["summary_60"]) == 60


def test_safe_url_rejects_control_characters() -> None:
    """来源链接含换行/制表符时不生成 Markdown 链接，避免断行注入。"""
    brief = _brief()
    for bad in (
        "https://example.test/a" + chr(10) + "b",
        "https://example.test/a" + chr(9) + "b",
    ):
        evidence = brief.evidence[0].model_copy(update={"source_url": bad})
        item = brief.model_copy(update={"evidence": [evidence]})
        text = render_markdown(item, exported_at=datetime(2027, 1, 3, tzinfo=UTC), cluster_id=32)
        assert "](https://example.test/a" not in text
        assert " — 甲产品" in text


def test_export_config_rejects_bad_option_days() -> None:
    with pytest.raises(ValidationError):
        ExportConfig.model_validate({"share_option_days": [7, 7]})
    with pytest.raises(ValidationError):
        ExportConfig.model_validate({"share_option_days": [7, 120]})
