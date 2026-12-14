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
