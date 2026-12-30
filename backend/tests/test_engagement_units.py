"""DR-042 收藏/反馈/删除记录的纯函数与配置单元测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.audit import (
    account_deletion_log_path,
    read_account_deletion_records,
    write_account_deletion_record,
)
from app.auth_config import AuthConfig, get_auth_config
from app.feedback_config import FeedbackConfig, get_feedback_config
from app.services.account import AccountDeletionOutcome
from app.services.favorites import FavoriteInputError, validate_idempotency_key
from app.services.feedback import (
    FeedbackInputError,
    stored_feedback_key,
    validate_feedback_content,
    validate_feedback_idempotency_key,
)


def test_feedback_config_defaults_and_validation() -> None:
    """配置默认值来自 config/feedback.yaml，跨字段约束非法时报错。"""
    cfg = get_feedback_config()
    assert cfg.feedback_min_chars == 1
    assert cfg.feedback_max_chars == 500
    assert cfg.idempotency_key_min == 8
    assert cfg.idempotency_key_max == 64
    with pytest.raises(ValueError):
        FeedbackConfig.model_validate(
            {
                "feedback_min_chars": 10,
                "feedback_max_chars": 5,
                "idempotency_key_min": 8,
                "idempotency_key_max": 64,
                "admin_list_default_limit": 20,
                "admin_list_max_limit": 100,
            }
        )
    with pytest.raises(ValueError):
        FeedbackConfig.model_validate(
            {
                "feedback_min_chars": 1,
                "feedback_max_chars": 500,
                "idempotency_key_min": 8,
                "idempotency_key_max": 64,
                "admin_list_default_limit": 200,
                "admin_list_max_limit": 100,
            }
        )


def test_bootstrap_loads_feedback_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 启动前会加载校验 config/feedback.yaml。"""
    from app import main as main_module

    calls: list[str] = []
    monkeypatch.setattr(main_module, "get_feedback_config", lambda: calls.append("feedback"))
    main_module._bootstrap()
    assert calls == ["feedback"]


def test_auth_config_has_account_deletion_log_path() -> None:
    """auth.yaml 必须声明删除记录路径，缺字段不通过校验。"""
    cfg = get_auth_config()
    assert cfg.account_deletion_log_path == "logs/account_deletions.jsonl"
    raw = cfg.model_dump()
    raw.pop("account_deletion_log_path")
    with pytest.raises(ValueError):
        AuthConfig.model_validate(raw)


def test_feedback_content_and_key_validation() -> None:
    """正文 trim/长度/安全字符与幂等键格式校验。"""
    cfg = get_feedback_config()
    assert validate_feedback_content("  有用  ", cfg) == "有用"
    assert (
        validate_feedback_content("第一行" + chr(10) + "第二行", cfg)
        == "第一行" + chr(10) + "第二行"
    )
    assert validate_feedback_content("a" + chr(13) + chr(10) + "b", cfg) == "a" + chr(10) + "b"
    assert validate_feedback_content("a" + chr(9) + "b", cfg) == "a" + chr(9) + "b"
    for bad in ("", "   ", "x" * 501, "a\x00b", "a\u202eb", "a\U000e0001b"):
        with pytest.raises(FeedbackInputError):
            validate_feedback_content(bad, cfg)
    assert validate_feedback_content("x" * 500, cfg) == "x" * 500
    assert validate_feedback_idempotency_key("12345678", cfg) == "12345678"
    assert (
        validate_feedback_idempotency_key(" 550e8400-e29b-41d4-a716-446655440000 ", cfg)
        == "550e8400-e29b-41d4-a716-446655440000"
    )
    for bad_key in (None, "", "short", "x" * 65, "abc defgh", "abc\u202edefgh"):
        with pytest.raises(FeedbackInputError):
            validate_feedback_idempotency_key(bad_key, cfg)


def test_favorite_idempotency_key_validation() -> None:
    """收藏幂等键与反馈同一规则，非法输入抛 FavoriteInputError。"""
    assert validate_idempotency_key("550e8400-e29b-41d4-a716-446655440000") == (
        "550e8400-e29b-41d4-a716-446655440000"
    )
    for bad_key in (None, "1234567", "x" * 65, "bad key here"):
        with pytest.raises(FavoriteInputError):
            validate_idempotency_key(bad_key)


def test_stored_feedback_key_namespace_is_stable() -> None:
    """登录反馈的库内幂等键按用户命名空间隔离，用户/客户端键不同结果不同。"""
    assert stored_feedback_key(7, "550e8400") == "user:7:550e8400"
    assert stored_feedback_key(8, "550e8400") != stored_feedback_key(7, "550e8400")


def test_account_deletion_record_has_counts_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """删除记录一行包含时间与计数，不含任何个人标识。"""
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    record = write_account_deletion_record(
        favorites_deleted=2, feedback_deleted=1, sessions_revoked=3, watch_deleted=0
    )
    assert record["favorites_deleted"] == 2
    assert record["feedback_deleted"] == 1
    assert record["sessions_revoked"] == 3
    assert "ts" in record
    target = account_deletion_log_path()
    raw = target.read_text(encoding="utf-8")
    assert raw.count("\n") == 1
    for forbidden in ("@example.com", "user_id", "email", "token", "password", "trace_id"):
        assert forbidden not in raw.lower()
    records = read_account_deletion_records()
    assert len(records) == 1
    assert set(records[0]) == {
        "ts",
        "favorites_deleted",
        "feedback_deleted",
        "sessions_revoked",
        "watch_deleted",
    }


def test_account_deletion_record_write_failure_is_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """删除记录写入失败只 warning，不抛异常阻断删除结果返回。"""
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    (tmp_path / "logs" / "account_deletions.jsonl").mkdir(parents=True)
    record = write_account_deletion_record(
        favorites_deleted=0, feedback_deleted=0, sessions_revoked=1, watch_deleted=0
    )
    assert record["sessions_revoked"] == 1
    assert read_account_deletion_records() == []


def test_account_deletion_outcome_dataclass() -> None:
    """删除结果计数 dataclass 字段完整。"""
    outcome = AccountDeletionOutcome(
        favorites_deleted=1, feedback_deleted=2, sessions_revoked=3, watch_deleted=0
    )
    assert outcome.favorites_deleted == 1
