"""DR-031 公开榜单接口配置、schema 与缓存健壮性的单元测试（代码正确性）。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api_config import ApiConfig, load_api_config


def test_load_api_config_defaults() -> None:
    """仓库 config/api.yaml 可加载，默认值符合设计简报。"""
    cfg = load_api_config()
    assert cfg.home_page_size == 20
    assert cfg.list_max_page_size == 50
    assert cfg.list_cache_ttl_seconds == 300
    assert cfg.redis_timeout_seconds == 0.5
    assert cfg.cache_key_prefix == "demandradar:public:clusters"


def test_api_config_rejects_home_size_above_max(tmp_path) -> None:
    """首页 page_size 不得大于列表接口上限，避免默认参数自身非法。"""
    path = tmp_path / "api.yaml"
    path.write_text(
        "home_page_size: 60\nlist_max_page_size: 50\n"
        "list_cache_ttl_seconds: 300\nredis_timeout_seconds: 0.5\n"
        "cache_key_prefix: test:clusters\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        load_api_config(path)


def test_api_config_rejects_bad_values() -> None:
    """TTL/超时/前缀非法时直接拒绝，不静默使用坏配置。"""
    with pytest.raises(ValidationError):
        ApiConfig(
            home_page_size=20,
            list_max_page_size=50,
            list_cache_ttl_seconds=0,
            redis_timeout_seconds=0.5,
            cache_key_prefix="x",
        )
    with pytest.raises(ValidationError):
        ApiConfig(
            home_page_size=20,
            list_max_page_size=50,
            list_cache_ttl_seconds=300,
            redis_timeout_seconds=-1,
            cache_key_prefix="x",
        )
    with pytest.raises(ValidationError):
        ApiConfig(
            home_page_size=20,
            list_max_page_size=50,
            list_cache_ttl_seconds=300,
            redis_timeout_seconds=0.5,
            cache_key_prefix="",
        )
