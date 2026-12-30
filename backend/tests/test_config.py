"""配置校验的单元测试（对应 DR-001 GWT-2）。

覆盖两层正确性：
- 代码正确性：missing_keys / get_settings 的边界行为（空值、缺键、齐全）。
- 业务结果正确性：缺键时进程必须无法启动，且错误信息点名缺哪个键——
  运维看到日志就能定位，不用去猜。
"""

from __future__ import annotations

import pytest

from app.config import REQUIRED_KEYS, MissingConfigError, missing_keys


def test_missing_keys_all_present_returns_empty() -> None:
    """全部键齐全时没有任何缺失项。"""
    env = {k: "v" for k in REQUIRED_KEYS}
    assert missing_keys(env) == []


def test_missing_keys_reports_each_absent_key() -> None:
    """缺两个键时，两个都要被点名，而不是只报第一个。"""
    env = {k: "v" for k in REQUIRED_KEYS}
    env.pop("LLM_API_KEY")
    env.pop("REDIS_URL")
    assert set(missing_keys(env)) == {"LLM_API_KEY", "REDIS_URL"}


def test_blank_value_counts_as_missing() -> None:
    """键存在但值为空，等同于缺失——空字符串不算配好。"""
    env = {k: "v" for k in REQUIRED_KEYS}
    env["DATABASE_URL"] = "   "
    assert missing_keys(env) == ["DATABASE_URL"]


def test_get_settings_raises_with_key_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_settings 缺键时抛 MissingConfigError，且消息里含键名。"""
    from app import config as config_module

    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setattr(config_module, "_env_files", lambda: ())
    config_module.get_settings.cache_clear()
    with pytest.raises(MissingConfigError) as exc:
        config_module.get_settings()
    assert "JWT_SECRET" in str(exc.value)
    config_module.get_settings.cache_clear()


def test_settings_loaded_when_complete() -> None:
    """配置齐全时能读出对象，且默认值符合说明书（温度 0.2、令牌 2 小时 / 7 天）。"""
    from app.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    assert settings.llm_temperature == 0.2
    assert settings.access_token_minutes == 120
    assert settings.refresh_token_days == 7
    assert settings.cookie_secure is False


def test_db_pool_settings_defaults_and_engine_uses_them() -> None:
    """连接池大小、溢出与等待超时来自配置（默认 8 / 8 / 5 秒），并在创建引擎时生效。"""
    from app import config as config_module
    from app import db as db_module

    config_module.get_settings.cache_clear()
    settings = config_module.get_settings()
    assert settings.db_pool_size == 8
    assert settings.db_max_overflow == 8
    assert settings.db_pool_timeout_seconds == 5.0

    db_module.reset_engine()
    engine = db_module.get_engine()
    try:
        assert engine.pool.size() == 8  # type: ignore[attr-defined]
        assert engine.pool._max_overflow == 8  # noqa: SLF001
        assert engine.pool._timeout == 5.0  # noqa: SLF001
    finally:
        db_module.reset_engine()


def test_db_pool_settings_override_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """连接池参数可由环境变量覆盖（DB_POOL_SIZE / DB_MAX_OVERFLOW / DB_POOL_TIMEOUT_SECONDS）。"""
    from app import config as config_module

    monkeypatch.setenv("DB_POOL_SIZE", "12")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "4")
    monkeypatch.setenv("DB_POOL_TIMEOUT_SECONDS", "2.5")
    config_module.get_settings.cache_clear()
    try:
        settings = config_module.get_settings()
        assert settings.db_pool_size == 12
        assert settings.db_max_overflow == 4
        assert settings.db_pool_timeout_seconds == 2.5
    finally:
        config_module.get_settings.cache_clear()


def test_jwt_secret_length_and_token_ttl_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """启动校验：JWT_SECRET 至少 32 字节；ACCESS_TOKEN_MINUTES 1–1440；REFRESH_TOKEN_DAYS 1–365。"""
    from app import config as config_module

    bad_cases = [
        ("JWT_SECRET", "short-secret"),
        ("ACCESS_TOKEN_MINUTES", "0"),
        ("ACCESS_TOKEN_MINUTES", "1441"),
        ("REFRESH_TOKEN_DAYS", "0"),
        ("REFRESH_TOKEN_DAYS", "366"),
    ]
    baseline_secret = "x" * 32
    monkeypatch.setenv("JWT_SECRET", baseline_secret)
    for key, value in bad_cases:
        monkeypatch.setenv(key, value)
        config_module.get_settings.cache_clear()
        try:
            with pytest.raises(MissingConfigError) as exc_info:
                config_module.get_settings()
            # 错误消息点名键名；密钥值绝不进异常文本
            assert key in str(exc_info.value)
            if key == "JWT_SECRET":
                assert value not in str(exc_info.value)
        finally:
            config_module.get_settings.cache_clear()
            if key == "JWT_SECRET":
                monkeypatch.setenv(key, baseline_secret)
            else:
                monkeypatch.delenv(key, raising=False)


def test_db_pool_settings_reject_invalid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """连接池参数越界（0 / 负数 / 过小超时）在读取配置时就报错，不带病启动。"""
    from pydantic import ValidationError

    from app import config as config_module

    bad_cases = [
        ("DB_POOL_SIZE", "0"),
        ("DB_POOL_SIZE", "65"),
        ("DB_MAX_OVERFLOW", "-1"),
        ("DB_POOL_TIMEOUT_SECONDS", "0"),
    ]
    for key, value in bad_cases:
        monkeypatch.setenv(key, value)
        config_module.get_settings.cache_clear()
        try:
            with pytest.raises(ValidationError):
                config_module.get_settings()
        finally:
            config_module.get_settings.cache_clear()
            monkeypatch.delenv(key, raising=False)
