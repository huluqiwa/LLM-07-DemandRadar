"""DR-043 后台簇审核纯函数与缓存失效单元测试。"""

from __future__ import annotations

from typing import Any

import pytest

from app.api_config import get_api_config
from app.pipeline.cluster_config import get_cluster_config
from app.services.cache_invalidation import invalidate_public_caches
from app.services.cluster_admin import (
    ClusterAdminInputError,
    _clean_optional_line,
    _clean_single_line,
    _clean_tags,
    _publish_gate_reasons,
)


def test_publish_gate_reasons_messages() -> None:
    """门禁原因与 GWT-1 文案一致：缺证据与缺产品分别列出。"""
    cfg = get_cluster_config()
    assert _publish_gate_reasons(5, 3, cfg) == []
    reasons = _publish_gate_reasons(4, 2, cfg)
    assert reasons == ["证据不足 5 条（当前 4 条）", "覆盖产品不足 3 款（当前 2 款）"]
    assert _publish_gate_reasons(0, 0, cfg) == [
        "证据不足 5 条（当前 0 条）",
        "覆盖产品不足 3 款（当前 0 款）",
    ]


def test_edit_field_cleaning_rules() -> None:
    """单行/可选行/标签清洗：长度、控制字符、去重与上限。"""
    cfg = get_cluster_config()
    assert _clean_single_line("  新标题  ", label="标题", max_chars=10) == "新标题"
    with pytest.raises(ClusterAdminInputError):
        _clean_single_line("   ", label="标题", max_chars=10)
    with pytest.raises(ClusterAdminInputError):
        _clean_single_line("x" * 11, label="标题", max_chars=10)
    with pytest.raises(ClusterAdminInputError):
        _clean_single_line("a\x00b", label="标题", max_chars=10)
    assert _clean_optional_line(None, label="一句话", max_chars=10) is None
    assert _clean_optional_line("   ", label="一句话", max_chars=10) is None
    assert _clean_optional_line(" 一句话 ", label="一句话", max_chars=10) == "一句话"
    with pytest.raises(ClusterAdminInputError):
        _clean_optional_line("x" * 11, label="一句话", max_chars=10)
    assert _clean_tags([" 场景A ", "场景A", "", "场景B"], label="场景标签", cfg=cfg) == [
        "场景A",
        "场景B",
    ]
    assert _clean_tags(None, label="场景标签", cfg=cfg) == []
    with pytest.raises(ClusterAdminInputError):
        _clean_tags([str(i) for i in range(cfg.admin_tags_max_items + 1)], label="场景", cfg=cfg)
    with pytest.raises(ClusterAdminInputError):
        _clean_tags(["x" * (cfg.admin_tag_max_chars + 1)], label="场景", cfg=cfg)
    with pytest.raises(ClusterAdminInputError):
        _clean_tags(["a\tb"], label="场景", cfg=cfg)


class _FakeCacheRedis:
    def __init__(self) -> None:
        self.keys = {
            "demandradar:public:clusters:gap:1:20": "1",
            "demandradar:public:cluster:5": "1",
            "demandradar:public:profile:7": "1",
            "other:key": "keep",
        }
        self.deleted: list[str] = []
        self.published: list[tuple[str, str]] = []
        self.fail = False

    async def scan_iter(self, *, match: str, count: int = 200) -> Any:
        if self.fail:
            raise ConnectionError("redis down")
        prefix = match.rstrip("*")
        for key in sorted(self.keys):
            if key.startswith(prefix):
                yield key

    async def delete(self, *keys: str) -> int:
        if self.fail:
            raise ConnectionError("redis down")
        removed = 0
        for key in keys:
            if key in self.keys:
                del self.keys[key]
                removed += 1
                self.deleted.append(key)
        return removed

    async def publish(self, channel: str, payload: str) -> int:
        if self.fail:
            raise ConnectionError("redis down")
        self.published.append((channel, payload))
        return 1


async def test_invalidate_public_caches_deletes_public_keys_and_publishes() -> None:
    """失效器删除三类公共缓存前缀并发布广播消息，其他 key 不动。"""
    cfg = get_api_config()
    fake = _FakeCacheRedis()
    ok = await invalidate_public_caches(
        reason="publish", cluster_id=5, redis_client=fake, config=cfg
    )
    assert ok is True
    assert set(fake.keys) == {"other:key"}
    assert len(fake.published) == 1
    channel, payload = fake.published[0]
    assert channel == cfg.cache_invalidate_channel
    assert '"scope": "public"' in payload or '"scope":"public"' in payload
    assert '"reason": "publish"' in payload or '"reason":"publish"' in payload
    assert '"cluster_id": 5' in payload or '"cluster_id":5' in payload


async def test_invalidate_public_caches_failure_is_swallowed() -> None:
    """Redis 故障只记 warning 返回 False，不抛异常阻断管理操作。"""
    fake = _FakeCacheRedis()
    fake.fail = True
    ok = await invalidate_public_caches(reason="archive", cluster_id=5, redis_client=fake)
    assert ok is False
