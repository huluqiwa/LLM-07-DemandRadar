"""公开榜单接口的静态配置：从项目 `config/api.yaml` 读取（改后重启生效）。

文件定位复用 `app.paths.find_config_file`：仓库根 `config/` 或容器内 `/config`。
缺文件 / 缺字段 / 取值越界直接抛错，不静默用坏配置。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from app.paths import find_config_file


class ApiConfig(BaseModel):
    """榜单首页与公开接口的参数（`config/api.yaml` 的强类型视图）。"""

    home_page_size: int = Field(ge=1, le=200)
    list_max_page_size: int = Field(ge=1, le=200)
    list_cache_ttl_seconds: int = Field(ge=1, le=86400)
    redis_timeout_seconds: float = Field(gt=0.0, le=10.0)
    cache_key_prefix: str = Field(min_length=1, max_length=200)
    profile_cache_ttl_seconds: int = Field(default=300, ge=1, le=86400)
    profile_cache_prefix: str = Field(
        default="demandradar:public:profile", min_length=1, max_length=200
    )
    profile_evidence_page_size: int = Field(default=20, ge=1, le=200)
    profile_evidence_max_page_size: int = Field(default=50, ge=1, le=200)
    profile_top_evidence_count: int = Field(default=3, ge=1, le=20)
    profile_feature_gap_count: int = Field(default=3, ge=1, le=20)
    profile_substitute_count: int = Field(default=3, ge=1, le=20)
    cluster_cache_ttl_seconds: int = Field(default=300, ge=1, le=86400)
    cluster_cache_prefix: str = Field(
        default="demandradar:public:cluster", min_length=1, max_length=200
    )
    cluster_evidence_page_size: int = Field(default=20, ge=1, le=200)
    cluster_evidence_max_page_size: int = Field(default=50, ge=1, le=200)
    cluster_reference_count: int = Field(default=3, ge=1, le=20)
    cluster_angle_config_file: str = Field(
        default="cluster_angles.yaml", min_length=1, max_length=200
    )
    cache_invalidate_channel: str = Field(
        default="demandradar:cache:invalidate", min_length=1, max_length=200
    )

    @model_validator(mode="after")
    def _home_size_not_above_max(self) -> ApiConfig:
        """首页默认 page_size 不得高于列表接口上限。"""
        if self.home_page_size > self.list_max_page_size:
            raise ValueError("home_page_size 不能大于 list_max_page_size")
        return self

    @model_validator(mode="after")
    def _profile_evidence_size_not_above_max(self) -> ApiConfig:
        """档案证据默认分页大小不得高于上限。"""
        if self.profile_evidence_page_size > self.profile_evidence_max_page_size:
            raise ValueError("profile_evidence_page_size 不能大于 profile_evidence_max_page_size")
        return self

    @model_validator(mode="after")
    def _cluster_evidence_size_not_above_max(self) -> ApiConfig:
        """需求卡证据默认分页大小不得高于上限。"""
        if self.cluster_evidence_page_size > self.cluster_evidence_max_page_size:
            raise ValueError("cluster_evidence_page_size 不能大于 cluster_evidence_max_page_size")
        return self


def load_api_config(path: Path | None = None) -> ApiConfig:
    """读取并校验 `api.yaml`。

    参数:
        path: 显式路径（测试用）；默认按 `app.paths` 定位。
    异常:
        FileNotFoundError / pydantic.ValidationError: 配置缺失或不合法。
    """
    cfg_path = path or find_config_file("api.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return ApiConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_api_config() -> ApiConfig:
    """进程级缓存读取公开接口配置。"""
    return load_api_config()
