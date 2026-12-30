"""纯函数：密码哈希校验、访问令牌（HS256 JWT）、刷新令牌生成与哈希、邮箱/密码形态校验。

不含数据库与 HTTP 依赖，便于单元测试；所有异常都不携带秘密值。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import bcrypt

#: bcrypt 只使用前 72 字节，超过会报错
BCRYPT_MAX_PASSWORD_BYTES = 72
#: 邮箱最大长度（RFC 5321 路径长度上限）
EMAIL_MAX_BYTES = 254
#: 允许的角色（与 app_user 约束一致）
ROLES = ("user", "admin")
_ACCESS_TYPE = "access"


class TokenInvalidError(ValueError):
    """访问令牌缺失、过期、签名错误或载荷不合法。"""


@dataclass(frozen=True, slots=True)
class AccessClaims:
    """已验签的访问令牌载荷。注意：角色以数据库为准，这里仅作记录。"""

    user_id: int
    role: str
    issued_at: datetime
    expires_at: datetime


def hash_password(password: str, *, cost: int) -> str:
    """把明文密码哈希为 bcrypt 字符串（cost 由配置传入，规范要求 >= 12）。

    异常:
        ValueError: 密码超 72 字节或 cost 不合法（bcrypt 抛出）。
    """
    data = password.encode("utf-8")
    if len(data) > BCRYPT_MAX_PASSWORD_BYTES:
        raise ValueError("password_too_long")
    salt = bcrypt.gensalt(rounds=cost)
    return bcrypt.hashpw(data, salt).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    """校验明文密码与 bcrypt 哈希是否匹配；格式异常/超长一律返回 False。"""
    try:
        data = password.encode("utf-8")
        if len(data) > BCRYPT_MAX_PASSWORD_BYTES:
            return False
        return bool(bcrypt.checkpw(data, password_hash.encode("ascii")))
    except (ValueError, TypeError):
        return False


@lru_cache(maxsize=4)
def dummy_password_hash(cost: int) -> str:
    """用于“邮箱不存在”时做等时校验的固定 dummy 哈希（不是任何用户的密码）。"""
    return hash_password("dummy-timing-equalizer", cost=cost)


def _b64url_encode(data: bytes) -> str:
    """无填充 URL-safe base64 编码。"""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    """无填充 URL-safe base64 解码（严格）。"""
    if not value or any(
        ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in value
    ):
        raise ValueError("invalid base64")
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _compact_json(payload: Mapping[str, object]) -> bytes:
    """紧凑 JSON 字节串（分隔符不含空格，键排序保证同输入同签名）。"""
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def create_access_token(
    user_id: int,
    role: str,
    *,
    secret: str,
    expires_minutes: int,
    now: datetime | None = None,
) -> str:
    """签发访问令牌（HS256 JWT）：claims sub/role/typ/iat/exp/jti。

    参数:
        user_id: 用户主键（>0）。
        role: user / admin。
        secret: JWT_SECRET（来自 .env）。
        expires_minutes: 有效期分钟（ACCESS_TOKEN_MINUTES，默认 120）。
        now: 注入的当前时间（测试用，默认 UTC 当前时间）。
    异常:
        ValueError: 参数不合法（如 secret 为空、role 不在白名单）。
    """
    if not secret:
        raise ValueError("secret_missing")
    if role not in ROLES:
        raise ValueError("role_invalid")
    issued = (now or datetime.now(UTC)).astimezone(UTC)
    expires = issued + timedelta(minutes=expires_minutes)
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, object] = {
        "sub": str(int(user_id)),
        "role": role,
        "typ": _ACCESS_TYPE,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": secrets.token_hex(8),
    }
    signing_input = (
        f"{_b64url_encode(_compact_json(header))}.{_b64url_encode(_compact_json(payload))}"
    )
    signature = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_b64url_encode(signature)}"


def decode_access_token(token: str, *, secret: str, now: datetime | None = None) -> AccessClaims:
    """校验访问令牌并返回载荷；任何不合法都抛 TokenInvalidError（统一 401）。

    严格只接受 HS256、typ 为 access、签名正确、未过期、sub 为数字、role 白名单。
    """
    if not secret or not token:
        raise TokenInvalidError("missing")
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenInvalidError("malformed")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        provided_sig = _b64url_decode(sig_b64)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise TokenInvalidError("decode_failed") from None
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise TokenInvalidError("payload_shape")
    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise TokenInvalidError("header_invalid")
    signing_input = f"{header_b64}.{payload_b64}"
    expected_sig = hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise TokenInvalidError("signature_invalid")
    if payload.get("typ") != _ACCESS_TYPE:
        raise TokenInvalidError("type_invalid")
    sub = payload.get("sub")
    role = payload.get("role")
    exp = payload.get("exp")
    iat = payload.get("iat")
    if not isinstance(sub, str) or not sub.isascii() or not sub.isdigit() or len(sub) > 19:
        raise TokenInvalidError("subject_invalid")
    try:
        user_id = int(sub)
    except ValueError:
        raise TokenInvalidError("subject_invalid") from None
    if user_id <= 0:
        raise TokenInvalidError("subject_invalid")
    if not isinstance(role, str) or role not in ROLES:
        raise TokenInvalidError("role_invalid")
    if (
        isinstance(exp, bool)
        or not isinstance(exp, int)
        or isinstance(iat, bool)
        or not isinstance(iat, int)
    ):
        raise TokenInvalidError("time_invalid")
    # 拒绝非正、倒挂或超出 datetime 可表示范围的时间戳，统一按令牌无效处理（不抛 500）
    max_timestamp = 253402300799  # 9999-12-31T23:59:59Z
    if iat <= 0 or exp <= 0 or iat > exp or exp > max_timestamp or iat > max_timestamp:
        raise TokenInvalidError("time_invalid")
    current = (now or datetime.now(UTC)).astimezone(UTC)
    if exp <= int(current.timestamp()):
        raise TokenInvalidError("expired")
    try:
        issued_at = datetime.fromtimestamp(iat, tz=UTC)
        expires_at = datetime.fromtimestamp(exp, tz=UTC)
    except (OverflowError, OSError, ValueError):
        raise TokenInvalidError("time_invalid") from None
    return AccessClaims(
        user_id=user_id,
        role=role,
        issued_at=issued_at,
        expires_at=expires_at,
    )


def generate_refresh_token() -> str:
    """生成不透明刷新令牌（32 字节随机数，URL-safe，约 43 字符）。"""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """刷新令牌入库前的不可逆摘要（SHA-256 hex）。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(raw: str) -> str:
    """邮箱归一化（去首尾空白 + 小写）并做格式校验。

    异常:
        ValueError: 空、超长、含空白、缺 @/域名点号等不合法形态。
    """
    email = (raw or "").strip().lower()
    if not email or len(email.encode("utf-8")) > EMAIL_MAX_BYTES:
        raise ValueError("email_invalid")
    if any(ch.isspace() or unicodedata.category(ch).startswith("C") for ch in email):
        raise ValueError("email_invalid")
    if email.count("@") != 1:
        raise ValueError("email_invalid")
    local, domain = email.split("@", 1)
    if not local or not domain or "." not in domain:
        raise ValueError("email_invalid")
    if domain.startswith(".") or domain.endswith(".") or ".." in domain:
        raise ValueError("email_invalid")
    return email


def password_shape_error(password: str, *, min_length: int, max_bytes: int) -> str | None:
    """检查新设密码的形态；合法返回 None，否则返回面向用户的中文提示。"""
    if not password or not password.strip():
        return "密码不能为空"
    data = password.encode("utf-8")
    if len(data) < min_length or len(data) > max_bytes:
        return f"密码长度需为 {min_length}–{max_bytes} 字节"
    if any(unicodedata.category(ch).startswith("C") for ch in password):
        return "密码包含不允许的字符"
    return None
