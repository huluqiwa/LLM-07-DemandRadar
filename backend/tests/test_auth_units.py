"""DR-041 鉴权纯函数与配置单元测试（不依赖数据库/HTTP）。

覆盖：auth.yaml 校验、bcrypt/JWT/刷新令牌/邮箱/密码形态、审计 JSONL 追加与字段安全。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import auth_config as auth_config_module
from app.audit import read_audit_events, write_audit_event
from app.auth_config import AuthConfig, load_auth_config
from app.auth_tokens import (
    TokenInvalidError,
    create_access_token,
    decode_access_token,
    dummy_password_hash,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    normalize_email,
    password_shape_error,
    verify_password,
)

SECRET = "unit-test-jwt-secret-0123456789abcdef"
NOW = datetime(2026, 12, 30, 12, 0, 0, tzinfo=UTC)


def _valid_auth_yaml() -> dict[str, object]:
    return {
        "max_failed_logins": 5,
        "lock_minutes": 15,
        "bcrypt_cost": 12,
        "password_min_length": 8,
        "password_max_bytes": 72,
        "access_cookie_name": "dr_access",
        "refresh_cookie_name": "dr_refresh",
        "refresh_cookie_path": "/api/auth",
        "audit_log_path": "logs/audit.jsonl",
        "account_deletion_log_path": "logs/account_deletions.jsonl",
    }


def test_repo_auth_config_loads_and_meets_red_lines() -> None:
    """仓库 config/auth.yaml 可加载：锁定 5 次/15 分钟、bcrypt cost 12、Cookie 名与路径固定。"""
    cfg = load_auth_config()
    assert cfg.max_failed_logins == 5
    assert cfg.lock_minutes == 15
    assert cfg.bcrypt_cost >= 12
    assert cfg.password_min_length == 8
    assert cfg.password_max_bytes == 72
    assert cfg.access_cookie_name == "dr_access"
    assert cfg.refresh_cookie_name == "dr_refresh"
    assert cfg.refresh_cookie_path == "/api/auth"
    assert cfg.audit_log_path == "logs/audit.jsonl"
    assert auth_config_module.get_auth_config() is auth_config_module.get_auth_config()


def test_auth_config_rejects_invalid_values(tmp_path: Path) -> None:
    """配置缺字段 / bcrypt cost < 12 / 长度倒挂 / Cookie 路径不以 / 开头 / Cookie 重名 都拒绝。"""
    identity = tmp_path / "auth.yaml"
    # 缺字段
    identity.write_text("max_failed_logins: 5\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_auth_config(identity)
    # 逐项非法
    bad_cases = [
        {"bcrypt_cost": 11},
        {"password_min_length": 9, "password_max_bytes": 8},
        {"password_max_bytes": 73},
        {"refresh_cookie_path": "api/auth"},
        {"access_cookie_name": "same", "refresh_cookie_name": "same"},
        {"max_failed_logins": 0},
        {"lock_minutes": 0},
    ]
    for patch in bad_cases:
        data = _valid_auth_yaml()
        data.update(patch)
        with pytest.raises(ValidationError):
            AuthConfig.model_validate(data)
    # 合法覆盖可加载
    good = _valid_auth_yaml()
    good.update({"bcrypt_cost": 13, "lock_minutes": 30, "refresh_cookie_path": "/api/auth"})
    cfg = AuthConfig.model_validate(good)
    assert cfg.bcrypt_cost == 13
    # 文件不存在
    with pytest.raises(FileNotFoundError):
        load_auth_config(tmp_path / "missing.yaml")


def test_password_hash_is_bcrypt_cost_12_and_verifies() -> None:
    """哈希以 $2b$12$ 开头；正确密码通过、错误密码失败；超 72 字节拒绝。"""
    password = "Correct-Horse-9!"
    hashed = hash_password(password, cost=12)
    assert hashed.startswith("$2b$12$")
    assert password not in hashed
    assert verify_password(password, hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password(password, "not-a-bcrypt-hash") is False
    too_long = "a" * 73
    with pytest.raises(ValueError):
        hash_password(too_long, cost=12)
    assert verify_password(too_long, hashed) is False
    # 等时对比用的 dummy 哈希同样满足 bcrypt cost 12 且不匹配任意常见密码
    dummy = dummy_password_hash(12)
    assert dummy.startswith("$2b$12$")
    assert verify_password(password, dummy) is False


def test_access_token_roundtrip_and_rejections() -> None:
    """JWT 往返成功；过期 / 篡改 / 错误密钥 / 错误算法 / 错误类型 / 非法载荷 全部拒绝。"""
    token = create_access_token(42, "user", secret=SECRET, expires_minutes=120, now=NOW)
    claims = decode_access_token(token, secret=SECRET, now=NOW + timedelta(minutes=119))
    assert claims.user_id == 42
    assert claims.role == "user"
    assert claims.expires_at == NOW + timedelta(minutes=120)
    # 过期
    with pytest.raises(TokenInvalidError):
        decode_access_token(token, secret=SECRET, now=NOW + timedelta(minutes=120))
    # 篡改载荷
    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload[:-2]}AA.{signature}"
    with pytest.raises(TokenInvalidError):
        decode_access_token(tampered, secret=SECRET, now=NOW)
    # 错误密钥
    with pytest.raises(TokenInvalidError):
        decode_access_token(token, secret="another-secret", now=NOW)
    # alg=none / 错误 typ / 非法角色
    import base64
    import hashlib
    import hmac

    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    def _make(header: dict, payload: dict, sign: bool = True) -> str:
        signing_input = (
            f"{_b64(json.dumps(header, separators=(',', ':')).encode())}."
            f"{_b64(json.dumps(payload, separators=(',', ':')).encode())}"
        )
        if not sign:
            return f"{signing_input}."
        sig = hmac.new(SECRET.encode(), signing_input.encode(), hashlib.sha256).digest()
        return f"{signing_input}.{_b64(sig)}"

    expired_payload = {
        "sub": "1",
        "role": "user",
        "typ": "access",
        "iat": int(NOW.timestamp()),
        "exp": int((NOW + timedelta(minutes=1)).timestamp()),
    }
    # alg none / HS512 头
    for header in (
        {"alg": "none", "typ": "JWT"},
        {"alg": "HS512", "typ": "JWT"},
        {"alg": "HS256", "typ": "OTHER"},
    ):
        with pytest.raises(TokenInvalidError):
            decode_access_token(_make(header, expired_payload, sign=False), secret=SECRET, now=NOW)
    # 错误 typ / 角色 / sub / 非数字 exp / Unicode 数字 / 时间戳越界或倒挂
    for bad_payload in (
        {**expired_payload, "typ": "refresh"},
        {**expired_payload, "role": "root"},
        {**expired_payload, "sub": "abc"},
        {**expired_payload, "sub": "0"},
        {**expired_payload, "sub": "²"},
        {**expired_payload, "sub": "9" * 20},
        {**expired_payload, "sub": "1" * 5000},
        {**expired_payload, "exp": "9999999999"},
        {**expired_payload, "exp": 10**30},
        {**expired_payload, "iat": 10**30},
        {**expired_payload, "iat": expired_payload["exp"] + 1},
        {**expired_payload, "exp": -1},
    ):
        with pytest.raises(TokenInvalidError):
            decode_access_token(
                _make({"alg": "HS256", "typ": "JWT"}, bad_payload), secret=SECRET, now=NOW
            )
    # 空 secret / 空 token
    with pytest.raises(TokenInvalidError):
        decode_access_token(token, secret="", now=NOW)
    with pytest.raises(TokenInvalidError):
        decode_access_token("", secret=SECRET, now=NOW)
    # 签发参数校验
    with pytest.raises(ValueError):
        create_access_token(1, "user", secret="", expires_minutes=1, now=NOW)
    with pytest.raises(ValueError):
        create_access_token(1, "root", secret=SECRET, expires_minutes=1, now=NOW)


def test_refresh_token_generation_and_hash() -> None:
    """刷新令牌为高熵随机串（不重复），哈希为 64 位十六进制且不可还原。"""
    first = generate_refresh_token()
    second = generate_refresh_token()
    assert first != second
    assert len(first) >= 40
    digest = hash_refresh_token(first)
    assert len(digest) == 64
    assert digest == hash_refresh_token(first)
    assert first not in digest
    assert all(ch in "0123456789abcdef" for ch in digest)


def test_email_normalization_and_password_shape() -> None:
    """邮箱去空白转小写并校验格式；密码 8–72 字节、拒绝空白/控制字符。"""
    assert normalize_email("  User@Example.COM ") == "user@example.com"
    for bad in (
        "",
        "   ",
        "no-at",
        "a@b",
        "a@b.",
        "@b.com",
        "a@@b.com",
        "a b@c.com",
        "a" * 250 + "@x.com",
    ):
        with pytest.raises(ValueError):
            normalize_email(bad)
    assert password_shape_error("12345678", min_length=8, max_bytes=72) is None
    assert password_shape_error("1234567", min_length=8, max_bytes=72) is not None
    assert password_shape_error("1234567 " + "x" * 65, min_length=8, max_bytes=72) is not None
    assert password_shape_error("        ", min_length=8, max_bytes=72) is not None
    assert password_shape_error("abc\x00defg", min_length=8, max_bytes=72) is not None
    assert password_shape_error("密码密码密码", min_length=8, max_bytes=72) is None


def test_bootstrap_loads_auth_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 启动前会校验 config/auth.yaml（缺失/非法不启动）。"""
    from app import main as main_module

    calls: list[str] = []
    monkeypatch.setattr(main_module, "get_auth_config", lambda: calls.append("auth"))
    main_module._bootstrap()
    assert calls == ["auth"]


def test_audit_jsonl_append_fields_and_no_sensitive_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """审计事件追加写入 logs/audit.jsonl（仅追加），字段齐全且不含密码/令牌/邮箱。"""
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    write_audit_event(
        "admin_access_denied",
        result="denied",
        user_id=7,
        role="user",
        method="POST",
        path="/api/admin/clusters/1/publish",
        reason="not_admin",
        trace_id="trace-123",
    )
    write_audit_event(
        "login_success",
        result="success",
        user_id=7,
        role="user",
        method="POST",
        path="/api/auth/login",
        trace_id="trace-456",
    )
    events = read_audit_events()
    assert len(events) == 2
    first = events[0]
    assert first["event"] == "admin_access_denied"
    assert first["result"] == "denied"
    assert first["user_id"] == 7
    assert first["role"] == "user"
    assert first["method"] == "POST"
    assert first["path"] == "/api/admin/clusters/1/publish"
    assert first["reason"] == "not_admin"
    assert first["trace_id"] == "trace-123"
    assert "ts" in first
    raw = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    assert raw.count("\n") == 2
    for forbidden in ("@example.com", "password", "dr_access", "dr_refresh", "token"):
        assert forbidden not in raw.lower()


def test_audit_write_failure_is_swallowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """审计写入失败（路径不可写）只记 warning，不抛异常阻断业务。"""
    monkeypatch.setenv("APP_RUNTIME_DIR", str(tmp_path))
    # 把 logs/audit.jsonl 的位置占成同名目录，制造写入失败
    (tmp_path / "logs" / "audit.jsonl").mkdir(parents=True)
    write_audit_event("login_success", result="success", user_id=1)
    assert read_audit_events() == []
