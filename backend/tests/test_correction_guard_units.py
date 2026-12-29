"""游客纠错防刷的纯函数单元测试（独立审查发现的 Blocker / Major 修复）。

覆盖四件事：
1. 客户端地址解析——不信任可伪造的转发头，只有配置了可信代理跳数才取对应一跳；
2. Redis 窗口计数闸——每次请求都保证计数键带过期时间且不续期，缓存故障时放行；
3. 两级闸的顺序与拒绝日志——开启按客户端闸时先判它，每个窗口只在第一次拒绝时记闸门名；
4. 入库前的字符检查——控制字符、孤立代理项、双向控制符、标签字符都拒绝，正常的 emoji 与阿拉伯文放行。
"""

from __future__ import annotations

import logging

import pytest

from app.rate_limit import resolve_client_address, window_allows
from app.search_config import SearchConfig, get_search_config
from app.services import public_search as search_service


class _MemoryRedis:
    """最小内存版计数器：支持 INCR 与带 NX 的 EXPIRE，可按需制造故障。"""

    def __init__(self, *, fail_incr: bool = False, fail_expire: bool = False) -> None:
        self.store: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self.fail_incr = fail_incr
        self.fail_expire = fail_expire

    async def incr(self, key: str) -> int:
        if self.fail_incr:
            raise ConnectionError("cache down")
        self.store[key] = self.store.get(key, 0) + 1
        return self.store[key]

    async def expire(self, key: str, ttl: int, nx: bool = False) -> bool:
        """与 Redis 7 一致：nx 且键已有过期时间时什么都不做。"""
        if self.fail_expire:
            raise ConnectionError("cache down")
        if nx and key in self.ttls:
            return False
        self.ttls[key] = ttl
        return True


def _limit_config(**overrides: object) -> SearchConfig:
    """默认开启按客户端闸（1 次/窗口）并给全站总闸 10 次额度的搜索配置。"""
    base: dict[str, object] = {
        "correction_per_client_enabled": True,
        "correction_rate_limit": 1,
        "correction_rate_window_seconds": 600,
        "correction_global_limit": 10,
        "correction_global_window_seconds": 3600,
    }
    return get_search_config().model_copy(update={**base, **overrides})


async def _allows(redis: _MemoryRedis, *, limit: int = 3, window_seconds: int = 120) -> bool:
    return await window_allows(
        redis, key="k", limit=limit, window_seconds=window_seconds, gate="test"
    )


# ------------------------------------------------------------------ 客户端地址解析


def test_resolve_client_address_ignores_forwarded_for_when_untrusted() -> None:
    """可信跳数为 0 时完全不看转发头，只认连接对端地址。"""
    assert resolve_client_address("203.0.113.9", "10.0.0.1", trusted_proxy_hops=0) == "10.0.0.1"
    assert resolve_client_address(None, "10.0.0.1", trusted_proxy_hops=0) == "10.0.0.1"


def test_resolve_client_address_uses_nth_hop_from_the_end() -> None:
    """跳数为 1 取最后一跳（最近一层可信代理追加的值），跳数为 2 取倒数第二跳。"""
    chain = "198.51.100.7, 203.0.113.5"
    assert resolve_client_address(chain, "10.0.0.1", trusted_proxy_hops=1) == "203.0.113.5"
    assert resolve_client_address(chain, "10.0.0.1", trusted_proxy_hops=2) == "198.51.100.7"


def test_resolve_client_address_falls_back_to_peer_when_chain_too_short() -> None:
    """转发链不足可信跳数、为空或只有空白时回退到连接对端，不抛错。"""
    assert resolve_client_address("203.0.113.5", "10.0.0.1", trusted_proxy_hops=2) == "10.0.0.1"
    assert resolve_client_address("  ,  ", "10.0.0.1", trusted_proxy_hops=1) == "10.0.0.1"
    assert resolve_client_address(None, None, trusted_proxy_hops=1) == ""


@pytest.mark.parametrize("hops", [-1, 1.5, "1"])  # type: ignore[list-item]
def test_resolve_client_address_rejects_invalid_hops(hops: object) -> None:
    """跳数必须是零或正整数，非法取值直接报错而不是静默放行。"""
    with pytest.raises(ValueError):
        resolve_client_address("203.0.113.5", "10.0.0.1", trusted_proxy_hops=hops)  # type: ignore[arg-type]


# ------------------------------------------------------------------ 窗口计数闸


async def test_window_allows_creates_key_with_ttl_and_blocks_beyond_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """首次计数即带过期时间；超过上限返回 False；只在第一次被拒时记一条告警。"""
    caplog.set_level(logging.WARNING, logger="app.rate_limit")
    redis = _MemoryRedis()
    results = [await _allows(redis) for _ in range(5)]
    assert results == [True, True, True, False, False]
    assert redis.ttls == {"k": 120}
    assert redis.store["k"] == 5
    assert caplog.text.count("rate limit window blocked: gate=test") == 1


async def test_window_allows_keeps_original_ttl_on_existing_key() -> None:
    """键已有过期时间时不重置，窗口长度不被续期。"""
    redis = _MemoryRedis()
    await _allows(redis, limit=5, window_seconds=60)
    await _allows(redis, limit=5, window_seconds=999)
    assert redis.ttls["k"] == 60


async def test_window_allows_heals_ttl_after_failed_expire(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """设置过期时间失败的那次请求放行并留下没有过期时间的键；下一次请求必须把过期时间补上。"""
    caplog.set_level(logging.WARNING, logger="app.rate_limit")
    redis = _MemoryRedis(fail_expire=True)
    assert await _allows(redis) is True
    assert redis.store["k"] == 1
    assert redis.ttls == {}
    assert "rate limit window degraded" in caplog.text

    redis.fail_expire = False
    assert await _allows(redis) is True
    assert redis.store["k"] == 2
    assert redis.ttls == {"k": 120}


async def test_window_allows_fails_open_when_cache_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """计数与设置过期时间都失败时放行并记录告警，不把故障变成对用户的拒绝。"""
    caplog.set_level(logging.WARNING, logger="app.rate_limit")
    redis = _MemoryRedis(fail_incr=True)
    assert await _allows(redis, limit=1) is True
    assert redis.store == {}
    assert "rate limit window degraded" in caplog.text


async def test_window_allows_rejects_invalid_limit_or_window() -> None:
    """上限与窗口必须是正数，非法配置直接报错。"""
    redis = _MemoryRedis()
    with pytest.raises(ValueError):
        await _allows(redis, limit=0)
    with pytest.raises(ValueError):
        await _allows(redis, window_seconds=0)


# ------------------------------------------------------------------ 两级闸的顺序与日志


async def test_rate_limit_checks_client_gate_before_global(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """开启按客户端闸时先判它：被它拒绝的请求不再消耗全站额度；日志只含闸门名。"""
    caplog.set_level(logging.WARNING, logger="app.rate_limit")
    redis = _MemoryRedis()
    cfg = _limit_config()
    address = "198.51.100.7"

    await search_service._enforce_correction_rate_limit(redis, client_address=address, cfg=cfg)
    with pytest.raises(search_service.CorrectionRateLimitedError):
        await search_service._enforce_correction_rate_limit(redis, client_address=address, cfg=cfg)

    global_key = search_service.CORRECTION_GLOBAL_LIMIT_KEY
    assert redis.store[global_key] == 1, "被按客户端闸拒绝的请求不应再计入全站额度"
    assert "rate limit window blocked: gate=client" in caplog.text
    assert address not in caplog.text
    assert all(address not in key for key in redis.store), "计数键不得含地址原文"


async def test_rate_limit_global_gate_always_applies_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """按客户端闸关闭时只剩全站总闸；第一次被拒记录 gate=global，且不建按客户端的计数键。"""
    caplog.set_level(logging.WARNING, logger="app.rate_limit")
    redis = _MemoryRedis()
    cfg = _limit_config(correction_per_client_enabled=False, correction_global_limit=1)

    await search_service._enforce_correction_rate_limit(
        redis, client_address="198.51.100.7", cfg=cfg
    )
    for _ in range(3):
        with pytest.raises(search_service.CorrectionRateLimitedError):
            await search_service._enforce_correction_rate_limit(
                redis, client_address="198.51.100.8", cfg=cfg
            )

    assert set(redis.store) == {search_service.CORRECTION_GLOBAL_LIMIT_KEY}
    assert caplog.text.count("rate limit window blocked: gate=global") == 1


async def test_rate_limit_skipped_without_cache_client() -> None:
    """没有缓存客户端时不做计数，直接放行。"""
    await search_service._enforce_correction_rate_limit(
        None, client_address="198.51.100.7", cfg=_limit_config(correction_global_limit=1)
    )


# ------------------------------------------------------------------ 入库前的字符检查


@pytest.mark.parametrize(
    "text",
    [
        "ab\x00cd",  # 控制字符
        "ab\ud800cd",  # 孤立高位代理项：无法按 UTF-8 编码入库
        "ab\udfff",  # 孤立低位代理项
        "ab\u202ecd",  # 双向覆盖符：可伪装候选项内容的显示
        "\u2066ab",  # 双向隔离符
        "ab\u202a",
        "ab\U000e0001cd",  # Unicode 标签字符：不可见，可夹带隐写文本
        "ab\U000e0041",
    ],
)
def test_has_unsafe_chars_rejects(text: str) -> None:
    """控制字符、孤立代理项、双向控制符、标签字符都判为不安全。"""
    assert search_service._has_unsafe_chars(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "记账 广告",
        "woman\u200dlaptop",  # 零宽连接符拼成的 emoji 序列
        "تطبيق جيد",  # 阿拉伯文（双向类别为 AL，不是控制符）
        "a\u200bb",  # 零宽空格
        "a\u200eb",  # 从左至右标记（LRM），双向文本里正常使用
        "café",
    ],
)
def test_has_unsafe_chars_allows_normal_text(text: str) -> None:
    """正常的中文、emoji 序列、阿拉伯文、方向标记、带变音符号的文本都放行。"""
    assert search_service._has_unsafe_chars(text) is False
