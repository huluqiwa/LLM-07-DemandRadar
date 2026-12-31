"""DR-044 词表配置纯函数/校验/发布单元测试。"""

from __future__ import annotations

import asyncio

import pytest

from app.services import reference_invalidation as ref_inv
from app.services import vocab_admin as vocab
from app.services.vocab_admin import VocabInputError
from app.vocab_admin_config import VocabAdminConfig, get_vocab_admin_config


def test_vocab_admin_config_defaults_and_ranges() -> None:
    """配置默认值来自 config/vocab_admin.yaml，非法区间拒绝。"""
    cfg = get_vocab_admin_config()
    assert cfg.dryrun_evidence_limit == 1000
    assert cfg.dryrun_query_limit == 1000
    assert cfg.dryrun_sample_limit == 20
    assert cfg.theme_keywords_max == 200
    assert cfg.theme_regex_max == 20
    assert cfg.intent_weight_min == 0.01
    assert cfg.intent_weight_max == 1.0
    assert cfg.dryrun_timeout_seconds > 0
    assert cfg.dryrun_theme_total_keywords_max >= cfg.theme_keywords_max
    assert cfg.theme_code_pattern.startswith("^[a-z]")
    raw = cfg.model_dump()
    raw["theme_priority_min"] = 10
    raw["theme_priority_max"] = 5
    with pytest.raises(ValueError):
        VocabAdminConfig.model_validate(raw)
    raw = cfg.model_dump()
    raw["intent_weight_min"] = 0.8
    raw["intent_weight_max"] = 0.2
    with pytest.raises(ValueError):
        VocabAdminConfig.model_validate(raw)


def test_theme_code_name_keywords_regex_validation() -> None:
    """主题 code/名称/关键词/正则校验：非法正则、嵌套量词、反向引用、控制字符都拒绝。"""
    cfg = get_vocab_admin_config()
    assert vocab._validate_theme_code("ads_wall_2", cfg) == "ads_wall_2"  # noqa: SLF001
    for bad in ("A", "1abc", "has space", "中文", ""):
        with pytest.raises(VocabInputError):
            vocab._validate_theme_code(bad, cfg)  # noqa: SLF001
    assert vocab._validate_theme_name("  新主题  ", cfg) == "新主题"  # noqa: SLF001
    for bad_name in ("", "x" * 41, "a\x00b", "a‮b"):
        with pytest.raises(VocabInputError):
            vocab._validate_theme_name(bad_name, cfg)  # noqa: SLF001
    assert vocab._validate_keywords([" 词A ", "词A", "", "词B"], cfg) == ["词A", "词B"]  # noqa: SLF001
    with pytest.raises(VocabInputError):
        vocab._validate_keywords([str(i) for i in range(201)], cfg)  # noqa: SLF001
    with pytest.raises(VocabInputError):
        vocab._validate_keywords(["x" * 51], cfg)  # noqa: SLF001
    assert vocab._validate_regexes(["开屏.{0,3}弹窗", "^vip$"], cfg) == [  # noqa: SLF001
        "开屏.{0,3}弹窗",
        "^vip$",
    ]
    # 既有种子里的“普通分组 + 交替 / 分组后不跟量词”必须继续放行
    valid_patterns = ["开屏.{0,6}(广告|弹窗)", "滚(蛋|开|远)", "(真|太|很)(垃圾|烂|差)"]
    assert vocab._validate_regexes(valid_patterns, cfg) == valid_patterns  # noqa: SLF001
    for bad_pattern in (
        "(",
        "[a-",
        "(a+)+",
        "(.*)*",
        "((a+))+",
        "(a|a)+",
        "(a|aa)+",
        "(a?){2,}",
        "(?:a|b)+",
        "(\\w+)\\1",
        "(?P<x>a+)(?P=x)",
        "(a+)(a+)(a+)(a+)(a+)(a+)b",
        "a*a*a*a*a*a*a*a*a*b",
        "a\x00b",
    ):
        with pytest.raises(VocabInputError):
            vocab._validate_regexes([bad_pattern], cfg)  # noqa: SLF001
    with pytest.raises(VocabInputError):
        vocab._validate_regexes(["x" * 201], cfg)  # noqa: SLF001


def test_intent_term_and_weight_validation() -> None:
    """意图词条与权重校验：长度/控制字符/范围。"""
    cfg = get_vocab_admin_config()
    assert vocab._validate_intent_term("  闪退  ", cfg) == "闪退"  # noqa: SLF001
    for bad in ("", "   ", "x" * 31, "a\x00b", "a‮b"):
        with pytest.raises(VocabInputError):
            vocab._validate_intent_term(bad, cfg)  # noqa: SLF001
    assert float(vocab._validate_weight(0.5, cfg)) == 0.5  # noqa: SLF001
    for bad_weight in (0.0, 0.001, 1.01, -1, float("nan"), float("inf")):
        with pytest.raises(VocabInputError):
            vocab._validate_weight(bad_weight, cfg)  # noqa: SLF001


class _FakePubRedis:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.published: list[tuple[str, str]] = []

    async def publish(self, channel: str, payload: str) -> int:
        if self.fail:
            raise ConnectionError("redis down")
        self.published.append((channel, payload))
        return 1


async def test_publish_reference_invalidation_success_and_failure() -> None:
    """发布 reference 失效消息；Redis 故障只返回 False 不抛异常。"""
    fake = _FakePubRedis()
    ok = await ref_inv.publish_reference_invalidation(redis_client=fake)
    assert ok is True
    assert len(fake.published) == 1
    assert '"scope": "reference"' in fake.published[0][1]
    bad = _FakePubRedis(fail=True)
    assert await ref_inv.publish_reference_invalidation(redis_client=bad) is False


def test_bootstrap_loads_vocab_admin_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 启动前会加载校验 config/vocab_admin.yaml。"""
    from app import main as main_module

    calls: list[str] = []
    monkeypatch.setattr(main_module, "get_vocab_admin_config", lambda: calls.append("vocab"))
    main_module._bootstrap()
    assert calls == ["vocab"]


async def test_reference_invalidation_loop_clears_cache_on_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """订阅循环收到 reference 消息会清空本进程参考缓存；取消时正常退出。"""
    from app.services import public_search as search_service

    search_service._reference_cache = {"stale": True}  # noqa: SLF001

    class _FakePubSub:
        def __init__(self) -> None:
            self.closed = False

        async def subscribe(self, channel: str) -> None:
            self.channel = channel

        async def listen(self):
            yield {"type": "message", "data": '{"scope": "public"}'}
            yield {"type": "message", "data": '{"scope": "reference"}'}
            raise asyncio.CancelledError

        async def aclose(self) -> None:
            self.closed = True

    pubsub = _FakePubSub()

    class _FakeRedis:
        @classmethod
        def from_url(cls, *args, **kwargs):
            return cls()

        def pubsub(self):
            return pubsub

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(ref_inv.Redis, "from_url", _FakeRedis.from_url)
    with pytest.raises(asyncio.CancelledError):
        await ref_inv.reference_invalidation_loop()
    assert search_service._reference_cache is None  # noqa: SLF001
    assert pubsub.closed is True


async def test_reference_cache_generation_guard_prevents_stale_writeback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """失效发生在重建途中时，旧快照不得写回缓存；下一次请求重新加载。"""
    from types import SimpleNamespace

    from app.services import public_search as search_service

    search_service.reset_reference_cache()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def _slow_load(_session: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await release.wait()
        return {"version": calls}

    monkeypatch.setattr(search_service, "_load_intent_inputs", _slow_load)
    cfg = SimpleNamespace(reference_cache_ttl_seconds=30.0)
    try:
        first = asyncio.create_task(
            search_service._reference_inputs(None, cfg)  # type: ignore[arg-type]
        )
        await started.wait()
        search_service.invalidate_reference_cache()
        release.set()
        loaded = await first
        assert loaded == {"version": 1}
        assert search_service._reference_cache is None  # noqa: SLF001
        second = await search_service._reference_inputs(None, cfg)  # type: ignore[arg-type]
        assert second == {"version": 2}
        assert search_service._reference_cache is not None  # noqa: SLF001
    finally:
        search_service.reset_reference_cache()


def test_theme_draft_total_limits() -> None:
    """草稿规则总量上限与重复 code 校验。"""
    from types import SimpleNamespace

    cfg = get_vocab_admin_config().model_copy(
        update={"dryrun_theme_total_keywords_max": 1, "dryrun_theme_total_regex_max": 0}
    )
    drafts = [
        SimpleNamespace(
            id=None,
            code="limit_a",
            name="甲",
            keywords=["词一", "词二"],
            regex_patterns=[],
            priority=0,
            is_active=True,
        )
    ]
    with pytest.raises(VocabInputError):
        vocab._draft_rules(drafts, cfg)  # noqa: SLF001
