"""DR-051 异步补采配置：`config/on_demand.yaml`（缺失/非法不启动）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.paths import find_config_file


class OnDemandConfig(BaseModel):
    """按词异步补采配置。"""

    enabled: bool = True
    max_apps: int = Field(default=3, ge=1, le=3)
    max_reviews: int = Field(default=20, ge=1, le=20)
    summary_max_chars: int = Field(default=60, ge=20, le=60)
    request_timeout_seconds: float = Field(default=30, gt=0, le=120)
    max_retries: int = Field(default=1, ge=0, le=3)
    max_active_jobs_per_user: int = Field(default=1, ge=1, le=3)
    daily_jobs_per_user: int = Field(default=3, ge=1, le=20)
    max_global_jobs: int = Field(default=50, ge=1, le=500)
    job_ttl_days: int = Field(default=7, ge=1, le=30)
    poll_seconds: int = Field(default=2, ge=1, le=30)
    stale_minutes: int = Field(default=15, ge=1, le=180)


def load_on_demand_config(path: Path | None = None) -> OnDemandConfig:
    """读取并校验 `on_demand.yaml`。"""
    cfg_path = path or find_config_file("on_demand.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return OnDemandConfig.model_validate(raw)


@lru_cache(maxsize=1)
def get_on_demand_config() -> OnDemandConfig:
    """进程级缓存读取异步补采配置（改文件后重启生效）。"""
    return load_on_demand_config()
