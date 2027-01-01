"""采集器静态配置：从项目 `config/collector.yaml` 读取（改后重启生效）。

文件定位见 `app.paths.find_config_file`：仓库根 `config/`（宿主机）或 `/config`（容器内只读挂载）。
配置缺文件 / 缺字段直接抛错，不静默用空值（与 .env 必需键同一原则）。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class AppStoreSettings(BaseModel):
    """App Store 采集源参数（iTunes 评论 RSS 与 lookup）。"""

    country: str = Field(min_length=2, max_length=2)
    review_rss_url: str = Field(min_length=1)
    lookup_url: str = Field(min_length=1)
    search_url: str | None = None
    max_pages: int = Field(ge=1, le=10)
    request_timeout_seconds: float = Field(gt=0)
    max_retries: int = Field(ge=0, le=10)
    backoff_base_seconds: float = Field(ge=0)
    backoff_max_seconds: float = Field(gt=0)
    request_interval_seconds: float = Field(ge=0)
    user_agent: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_search(self) -> AppStoreSettings:
        if self.search_url is not None:
            if "{term}" not in self.search_url or "{limit}" not in self.search_url:
                raise ValueError("appstore.search_url 必须包含 {term} 与 {limit} 占位符")
        return self


class SuggestSettings(BaseModel):
    """百度联想词采集参数（DR-046）。"""

    endpoint: str = Field(min_length=1)
    timeout_seconds: float = Field(gt=0)
    max_retries: int = Field(ge=0, le=10)
    backoff_base_seconds: float = Field(ge=0)
    backoff_max_seconds: float = Field(gt=0)
    request_interval_seconds: float = Field(ge=0)
    max_seeds: int = Field(ge=1, le=1000)
    max_results_per_seed: int = Field(ge=1, le=50)
    max_consecutive_failures: int = Field(default=5, ge=1, le=100)
    user_agent: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> SuggestSettings:
        if "{seed}" not in self.endpoint:
            raise ValueError("suggest.endpoint 必须包含 {seed} 占位符")
        return self


class CollectorConfig(BaseModel):
    """采集源配置总览（后续渠道在此追加同名字段）。"""

    appstore: AppStoreSettings
    suggest: SuggestSettings | None = None


def load_collector_config(path: Path | None = None) -> CollectorConfig:
    """读取并校验 `collector.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 规则定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 配置缺失或不合法。
    """
    cfg_path = path or find_config_file("collector.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return CollectorConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_collector_config() -> CollectorConfig:
    """进程级缓存读取采集器配置。"""
    return load_collector_config()
