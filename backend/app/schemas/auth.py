"""鉴权与登录接口的数据结构（DR-041）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CredentialsRequest(BaseModel):
    """登录 / 注册请求体：只接收邮箱与密码两个字段（多余字段忽略）。"""

    model_config = ConfigDict(extra="ignore")

    email: str = Field(min_length=1, max_length=512)
    password: str = Field(min_length=1, max_length=512)


class AuthUser(BaseModel):
    """返回给前端的公开用户信息（不含密码哈希、锁定计数等内部字段）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: Literal["user", "admin"]


class AuthResponse(BaseModel):
    """登录 / 注册 / 刷新 / 当前用户接口的统一响应体。"""

    user: AuthUser
