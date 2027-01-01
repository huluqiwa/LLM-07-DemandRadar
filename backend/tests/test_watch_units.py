"""DR-049 监控词：配置、归一化、输入校验单元测试。"""

from __future__ import annotations

import pytest

from app.services.watch_keywords import (
    WatchInputError,
    build_watch_sources,
    keyword_key,
    normalize_keyword,
    validate_keyword,
)
from app.watch_config import WatchConfig, get_watch_config


def test_normalize_and_key() -> None:
    """NFKC、空白压缩与 casefold 保证同词不同写法归一。"""
    assert normalize_keyword("  记账  广告  ") == "记账 广告"
    assert keyword_key("  ＡＩ  记账 ") == "ai 记账"
    assert normalize_keyword("记账\u3000广告") == "记账 广告"


def test_validate_keyword_accepts_safe_word() -> None:
    cfg = get_watch_config()
    keyword, key = validate_keyword(" 记账 广告 ", cfg)
    assert keyword == "记账 广告"
    assert key == "记账 广告"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "a",
        "x" * 31,
        "http://example.com",
        "记账\x01广告",
        "查个人信息",
        "!!!",
        "13800138000",
        "person@example.com",
        "110101199001011234",
    ],
)
def test_validate_keyword_rejects_bad_input(raw: str) -> None:
    """长度/链接/控制字符/黑名单/无文字数字均拒绝。"""
    with pytest.raises(WatchInputError):
        validate_keyword(raw)


def test_watch_config_rejects_unknown_source() -> None:
    """来源必须在 demand_probe.yaml 中存在。"""
    cfg = get_watch_config()
    with pytest.raises(ValueError):
        WatchConfig.model_validate({**cfg.model_dump(), "sources": ["unknown"]})


def test_build_watch_sources_uses_configured_subset() -> None:
    """只构造配置白名单内的源，默认百度+360。"""
    sources = build_watch_sources(get_watch_config())
    assert {source.key for source in sources} == {"baidu", "360"}
    assert all(source.timeout_seconds == 5 for source in sources)


def test_user_limit_constant_is_five() -> None:
    assert get_watch_config().max_keywords_per_user == 5
