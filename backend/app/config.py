"""项目配置读取与启动校验。

设计要点：
1. 大模型、数据库、嵌入、鉴权的配置只从项目根目录 `.env` 读取；
   代码里不出现任何供应商名/模型名/端点字面量。
2. 启动时缺键直接失败并点名缺哪个键，不允许带着空配置静默运行（AGENTS.md A.2-1）。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

#: 必须存在的键。缺任何一个都不启动。
REQUIRED_KEYS: tuple[str, ...] = (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL_FAST",
    "LLM_MODEL_STRONG",
    "BGE_M3_ENDPOINT",
    "DATABASE_URL",
    "REDIS_URL",
    "JWT_SECRET",
)


def _env_files() -> tuple[str, ...]:
    """按优先级返回候选 .env 路径：项目根目录优先，其次当前工作目录。"""
    here = Path(__file__).resolve()
    root = here.parents[2]  # backend/app/config.py -> 项目根
    candidates = [root / ".env", Path.cwd() / ".env"]
    return tuple(str(p) for p in candidates if p.exists())


class Settings(BaseSettings):
    """全部运行时配置。字段名与 .env 键名大小写不敏感对应。"""

    model_config = SettingsConfigDict(
        env_file=_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # 大模型（仅离线批处理使用）
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model_fast: str = ""
    llm_model_strong: str = ""
    llm_temperature: float = 0.2
    llm_timeout_seconds: int = 30

    # 嵌入服务（本项目 compose 自建的 bge-m3）
    bge_m3_endpoint: str = ""
    bge_m3_timeout_seconds: int = 60
    bge_m3_batch_size: int = 8

    # 数据存储
    database_url: str = ""
    redis_url: str = ""
    # 每个进程一份连接池；总连接数约 = API_WORKERS × (pool_size + max_overflow)
    #   + worker/scheduler 各 (pool_size + max_overflow)，
    #   须小于 POSTGRES_MAX_CONNECTIONS（默认 200）
    db_pool_size: int = Field(default=8, ge=1, le=64)
    db_max_overflow: int = Field(default=8, ge=0, le=64)
    db_pool_timeout_seconds: float = Field(default=5.0, gt=0, le=60)

    # 鉴权
    jwt_secret: str = ""
    access_token_minutes: int = 120
    refresh_token_days: int = 7
    cookie_secure: bool = False
    admin_email: str = ""
    admin_init_password: str = ""

    # 运行环境
    app_env: str = "dev"
    log_level: str = "INFO"
    tz: str = "Asia/Shanghai"


class MissingConfigError(RuntimeError):
    """必需配置缺失。消息中包含缺失的键名，便于运维定位。"""


def missing_keys(env: dict[str, str] | None = None) -> list[str]:
    """返回缺失的必需键名；`env` 用于测试注入，默认读进程环境与 .env。"""
    if env is None:
        merged: dict[str, str] = {}
        for path in _env_files():
            for line in Path(path).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                merged[key.strip()] = value.strip()
        merged.update(os.environ)
        env = merged
    return [k for k in REQUIRED_KEYS if not (env.get(k) or "").strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """读取配置；缺必需键时抛 MissingConfigError（由入口捕获后退出）。"""
    miss = missing_keys()
    if miss:
        raise MissingConfigError(
            "缺少必需配置: " + ", ".join(miss) + "。请在项目根目录 .env 中补齐。"
        )
    settings = Settings()
    # 关键配置的启动期范围校验（错误消息不包含任何密钥值）
    if len(settings.jwt_secret.encode("utf-8")) < 32:
        raise MissingConfigError(
            "JWT_SECRET 长度不足 32 字节，请在项目根目录 .env 中用 openssl rand -hex 32 生成"
        )
    if not 1 <= settings.access_token_minutes <= 1440:
        raise MissingConfigError("ACCESS_TOKEN_MINUTES 需在 1–1440 之间")
    if not 1 <= settings.refresh_token_days <= 365:
        raise MissingConfigError("REFRESH_TOKEN_DAYS 需在 1–365 之间")
    return settings
