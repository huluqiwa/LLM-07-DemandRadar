"""DR-053 结构化需求标签纯函数单元测试。"""

from __future__ import annotations

import json
import re

import pytest

from app.evidence_tags_config import EvidenceTagsConfig, get_evidence_tags_config
from app.services.evidence_tags import (
    EvidenceInput,
    EvidenceTagValidationError,
    build_evidence_block,
    parse_tags_response,
    redact_pii,
    render_tags_prompt,
    rule_extract,
)


def _response(*tags: dict[str, object]) -> str:
    return json.dumps({"tags": list(tags)}, ensure_ascii=False)


def test_config_loads_seven_types() -> None:
    cfg = get_evidence_tags_config()
    assert len(cfg.tag_types) == 7
    assert "switching_intent" in cfg.tag_types
    assert cfg.max_quote_chars <= 60


def test_redact_pii() -> None:
    cfg = get_evidence_tags_config()
    text = redact_pii(
        "联系我 138-0013-8000 / 13800138000 或 a@b.com，"
        "身份证 110101199001011234，QQ 12345678，尾号 1380013",
        cfg,
    )
    assert "138" not in text
    assert "a@b.com" not in text
    assert "110101199001011234" not in text
    assert "12345678" not in text
    assert not re.search(r"\d{6,}", text)
    assert text.count("[已隐藏]") >= 5


def test_rule_extract_finds_switch_and_price_intent() -> None:
    cfg = get_evidence_tags_config()
    tags = rule_extract("已经换用 iCost 了，愿意付费去广告", cfg)
    types = {tag.tag_type for tag in tags}
    assert "switching_intent" in types
    assert "willingness_to_pay" in types
    assert all(tag.method == "rule" and tag.quote_60 for tag in tags)


def test_render_prompt_and_block() -> None:
    cfg = get_evidence_tags_config()
    row = EvidenceInput(
        id=7,
        product_name="甲产品",
        rating=1,
        review_date="2026-12-20",
        summary="希望增加无广告版",
    )
    block = build_evidence_block([row], cfg)
    assert "[E7]" in block and "甲产品" in block
    template = "类型：{tag_types}\n证据：{evidence_block}\n最多 {max_tags} 条"
    prompt = render_tags_prompt(template, evidence_block=block, config=cfg)
    assert "switching_intent" in prompt and "[E7]" in prompt


def test_parse_tags_accepts_valid_quote_and_drops_bad_cases() -> None:
    cfg = get_evidence_tags_config()
    summary = "广告太多，已经换用 iCost 了"
    content = _response(
        {
            "evidence_id": 7,
            "tag_type": "switching_intent",
            "value": "换用 iCost",
            "confidence": "high",
            "quote": "已经换用 iCost 了",
        },
        {
            "evidence_id": 7,
            "tag_type": "requested_feature",
            "value": "无广告版",
            "confidence": "medium",
            "quote": "并不存在的原文",
        },
        {
            "evidence_id": 999,
            "tag_type": "jtbd",
            "value": "快速记账",
            "confidence": "medium",
            "quote": "广告太多",
        },
    )
    tags, rejected = parse_tags_response(content, allowed_summaries={7: summary}, config=cfg)
    assert len(tags) == 1
    assert tags[0].tag_type == "switching_intent"
    assert rejected == 2


def test_parse_tags_rejects_invalid_json_and_types() -> None:
    cfg = get_evidence_tags_config()
    with pytest.raises(EvidenceTagValidationError):
        parse_tags_response("not json", allowed_summaries={1: "摘要"}, config=cfg)
    bad_type = _response(
        {
            "evidence_id": 1,
            "tag_type": "unknown",
            "value": "x",
            "confidence": "high",
            "quote": "摘要",
        }
    )
    tags, rejected = parse_tags_response(bad_type, allowed_summaries={1: "摘要"}, config=cfg)
    assert tags == [] and rejected == 1


def test_config_rejects_unknown_tag_types() -> None:
    cfg = get_evidence_tags_config()
    data = cfg.model_dump()
    data["tag_types"] = ["jtbd"]
    with pytest.raises(ValueError):
        EvidenceTagsConfig.model_validate(data)


def test_parse_tags_rejects_html_script_and_control_chars() -> None:
    cfg = get_evidence_tags_config()
    summary = "摘要包含\u202e控制字符"
    content = _response(
        {
            "evidence_id": 1,
            "tag_type": "jtbd",
            "value": "<script>alert(1)</script>",
            "confidence": "high",
            "quote": "摘要",
        },
        {
            "evidence_id": 1,
            "tag_type": "jtbd",
            "value": "javascript:alert(1)",
            "confidence": "high",
            "quote": "摘要",
        },
        {
            "evidence_id": 1,
            "tag_type": "jtbd",
            "value": "控制字符值",
            "confidence": "high",
            "quote": "摘要包含\u202e控制字符",
        },
    )
    tags, rejected = parse_tags_response(content, allowed_summaries={1: summary}, config=cfg)
    assert tags == []
    assert rejected == 3


def test_build_evidence_block_sanitizes_product_name() -> None:
    cfg = get_evidence_tags_config()
    row = EvidenceInput(
        id=8,
        product_name="甲产品\u202e",
        rating=None,
        review_date="2026-12-20",
        summary="希望增加无广告版",
    )
    block = build_evidence_block([row], cfg)
    assert "甲产品" in block
    assert "\u202e" not in block
