"""鉴权与登录的静态配置：读取 `config/auth.yaml` 并做取值校验。

缺文件、缺字段或取值越界直接抛错，不带病启动（与 search_config 同风格）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class AuthConfig(BaseModel):
    """`config/auth.yaml` 的强类型视图。"""

    max_failed_logins: int = Field(ge=1, le=100)
    lock_minutes: int = Field(ge=1, le=1440)
    # 规范要求 bcrypt cost >= 12；上限收紧到 16 防止误配置导致登录极慢
    bcrypt_cost: int = Field(ge=12, le=16)
    password_min_length: int = Field(ge=8, le=64)
    # bcrypt 输入上限 72 字节
    password_max_bytes: int = Field(ge=8, le=72)
    access_cookie_name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    refresh_cookie_name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    refresh_cookie_path: str = Field(min_length=1, max_length=128)
    audit_log_path: str = Field(min_length=1, max_length=255)
    account_deletion_log_path: str = Field(min_length=1, max_length=255)

    @model_validator(mode="after")
    def _validate_pairs(self) -> AuthConfig:
        """跨字段约束：最小长度不得大于最大字节数，路径必须以 / 开头，两个 Cookie 名不得相同。"""
        if self.password_min_length > self.password_max_bytes:
            raise ValueError("password_min_length 不能大于 password_max_bytes")
        if not self.refresh_cookie_path.startswith("/"):
            raise ValueError("refresh_cookie_path 必须以 / 开头")
        if self.access_cookie_name == self.refresh_cookie_name:
            raise ValueError("access_cookie_name 与 refresh_cookie_name 不能相同")
        return self


def load_auth_config(path: Path | None = None) -> AuthConfig:
    """读取并校验 `auth.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 文件或取值不合法。
    """
    cfg_path = path or find_config_file("auth.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return AuthConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_auth_config() -> AuthConfig:
    """进程级缓存读取鉴权配置（改文件后重启生效）。"""
    return load_auth_config()
